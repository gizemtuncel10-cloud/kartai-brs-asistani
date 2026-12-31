"""Modelle madde yazımı.

1. Eşleştirme: Excel'deki her satır bir kuraldır; kartta karşılığı var mı ve hangi devre için, model söyler, kod dayanağı
   denetler. Karşılığı olmayan kural yazılmaz, nedeni bildirilir.
2. Yazım: uygulanan kurallar başlık başlık, yalnız ilgili parçaların ayrıntısıyla yazdırılır. Kuralı olmayan fonksiyonel
   başlıklar kartın verisinden genel kalıpla yazılır.
3. Denetim (kod): dayanak gerçek mi, sayı kartın verisinde var mı, örnekten kopyalanan değer ya da yer tutucu kalmış mı.

Biten her çağrı diske yazılır; aynı girdiyle yeniden başlatınca sorulmaz.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import prompts
from .board import Board, natural
from .examples import Example, ExampleSheet, fold
from .derive import Derived
from .diagram import block_interface, interface_name
from .facts import BoardFacts
from .limits import Limits, near_duplicates
from .llm.client import LLMError
from .llm.json_call import Cancelled, EmptyAnswer, TokenEstimate, ask_json
from .outline import Section
from .quantity import find_quantities, fmt, known, pool_of
from .requirements import Requirement, interface_requirements

INPUT_RATIO = 0.55
RULES_PER_MATCH = 8
RULES_PER_WRITE = 5
FILL_BATCH = 4
DETAIL_PARTS = 10
TBD_FLAG = "TBD değeri tamamlayın"
# Excel'deki arayüz / konu -> datasheet'i incelenecek parçaların tanınması (tür, tanım, amaç, pin ve hat adları, blok adı)
_FAMILY = (
    (r"power|guc|besleme|ltc|oring|sequence|interruption|protection|koruma", r"regulat|convert|donustur|\bldo\b|buck|boost|surge|hot.?swap|oring|ideal di|supervis"
     r"|sequenc|koruma|protect|power|guc|gerilim|efuse|load switch|current limit"),
    (r"discrete|ayrik", r"discrete|\bdisc|comparator|karsilastir|low.?side|high.?side|open.?(gnd|ground)|28v.?open|relay|role|low side|high side|anahtar(?!lama)|switch(?!ing)"),
    (r"1553", r"1553"), (r"422|485|232", r"422|485|232|\bhat (surucu|alici)|line (driver|receiver)"), (r"\bcan\b", r"\bcan\b|canh|canl|can_"),
    (r"429|arinc", r"429|arinc"), (r"\bspi\b", r"(?<![a-z])q?spi(?![a-z])|mosi|miso|sclk"), (r"i2c|smbus", r"i2c|\bsda\b|_sda|smbus|\bscl\b"),
    (r"ethernet|\beth", r"ethernet|\bphy\b|mdio|rgmii|sgmii|mdi\d|1000base|100base"), (r"clock|saat", r"clock|osc|osil|kristal|crystal|\bpll\b|jitter|jtag"),
    (r"analog|rtd|rvdt|frequency|potan", r"\badc\b|analog|amplif|yukselt|rtd|rvdt|lvdt|sensor|resolver|frekans|instrument"),
    (r"video|hdmi|sdi|display", r"hdmi|\bsdi\b|display|video|818|serdes|lvds|serializ"), (r"pcie|pci", r"pcie|pci express|pci_"), (r"\busb\b", r"\busb"))
WHY = {"system": "sistem kararı", "datasheet": "datasheet'te bulunamadı"}
RETRY_WAITS = (20, 60)
FATAL = {401, 403, 404}
POWER_SECTION = "2.2"
GENERAL_FLAG = "Bu konu için Excel'de kural yok; genel kalıpla yazıldı"
_VAGUE = re.compile(r"\b(should|adequate(?:ly)?|sufficient(?:ly)?|appropriate(?:ly)?|approximately|user[- ]friendly)\b", re.I)
_MUST_TR = re.compile(r"m[ae]l[ıi](?:d[ıi]r|lar|ler)?\b", re.I)
_PLACEHOLDER = re.compile(r"\[(?!TBD\]|\d+(?::\d+)?\])(?:[^\]]{2,}|[A-Za-z])\]|<[A-Za-zÇĞİÖŞÜçğıöşü][^<>]{0,40}>"
                          r"|\b(?:VOLTAGE|CURRENT|RESISTANCE|TOLERANCE) (?:LEVEL|VALUE)\b")
_RANGE = re.compile(r"([A-Za-z]\w*?)\[(\d+):(\d+)\]")
_SUBJECT = re.compile(r"(?:^|[.\n]\s*)(?:The |Each )?([A-Z][A-Z0-9_\-]{2,})(?: [A-Z]{2})?(?: [Bb]oard)? shall\b")
_EXAMPLE_CONNECTOR = re.compile(r"(?<![\w-])(?:KN|CN|XS|J|P)\d{1,3}(?!\w)")
_EDGES = re.compile(r"10\s*%\s*(?:to|-|–|ile)\s*90\s*%|90\s*%\s*(?:to|-|–|ile)\s*10\s*%")       # yükselme süresinin ölçüm noktaları
_ALTERNATIVE = re.compile(r"\b(limit|reduce|clamp|warn)\w* or (disable|disconnect|shut)\w*", re.I)
_COUNT = re.compile(r"\((\d+)\)")
_NOT_A_BOARD = {"FPGA", "BOARD", "SOC", "CPU", "MCU", "CPLD", "PHY", "RTC", "ADC", "DAC", "EEPROM", "CAN", "SPI", "I2C", "UART", "USB",
                "LED", "RS-422", "RS-232", "RS-485", "ARINC-429", "MIL-STD-1553", "MIL-STD-1553B", "PCIE", "JTAG", "RVDT", "RTD"}


@dataclass
class Rule:
    id: str
    example: Example

    def payload(self) -> dict:
        e = self.example
        return {k: v for k, v in (("id", self.id), ("interface", e.interface), ("topic", e.section), ("good_example", e.good), ("bad_example", e.bad),
                                  ("extra_info", e.info), ("guidance", e.guidance)) if v}


@dataclass
class RuleResult:
    rule: Rule
    status: str                          # "written" | "skipped" | "failed"
    reason: str = ""
    sections: list[str] = field(default_factory=list)
    count: int = 0


@dataclass
class WriteResult:
    requirements: list[Requirement] = field(default_factory=list)
    rules: list[RuleResult] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    cancelled: bool = False
    tbd: int = 0                         # TBD kalan madde sayısı
    uncovered: int = 0                   # hiçbir maddede geçmeyen konnektör hattı sayısı


@dataclass
class _Job:
    """Tek model çağrısı. ``split`` işi küçültür (düşünen model cevap yazmadığında)."""
    name: str
    run: Callable[[], None]
    split: Callable[[], list["_Job"]] | None = None


def is_general(e: Example) -> bool:
    return fold(e.section) in ("", "genel", "general", "all", "tum bolumler")


def example_tokens(sheet: ExampleSheet | None) -> set[str]:
    """Örneklerdeki VOLTAGE_LEVEL, [BOARD_NAME] gibi yer tutucular: çıktıda kalmamalı."""
    text = " ".join(f"{e.good} {e.bad}" for e in sheet.examples) if sheet else ""
    return set(re.findall(r"\b[A-Za-z0-9]+(?:_[A-Za-z0-9]+)+\b", text))


class Writer:
    def __init__(self, board: Board, datasheets: dict | None, sheet: ExampleSheet | None, outline: list[Section],
                 client, lang: str = "en", cache_dir: Path | None = None,
                 log: Callable[[str], None] = lambda _m: None, progress: Callable[[int, int], None] = lambda _d, _t: None,
                 cancelled: Callable[[], bool] = lambda: False, sleep: Callable[[float], None] = time.sleep) -> None:
        self.board, self.outline, self.client, self.lang = board, outline, client, lang
        self.facts = BoardFacts(board, datasheets)
        self.limits = Limits(self.facts)
        self.derived = Derived(self.facts, self.limits)
        self.input_data = self.derived.inputs()
        self.sheet = sheet
        examples = sheet.examples if sheet else []
        self.rules = [Rule(f"R{e.row}", e) for e in examples if not is_general(e)]
        self.style = [Rule(f"R{e.row}", e).payload() for e in examples if is_general(e)]
        self.cache_dir, self.log, self.progress, self.cancelled, self.sleep = cache_dir, log, progress, cancelled, sleep
        self.tokens = TokenEstimate()
        own = {n.rpartition("/")[2] for n in self.facts.nets} | self.facts.nets | set(self.facts.parts)
        self.net_names = own
        self.placeholders = {t for t in example_tokens(sheet) if t not in own and t not in board.name}
        text = "\n".join(f"{e.good}\n{e.bad}" for e in examples)
        names = set(_SUBJECT.findall(text)) - _NOT_A_BOARD | set(_EXAMPLE_CONNECTOR.findall(text))
        self.foreign = {t for t in names if t not in own and t not in board.name} - self.placeholders
        self.example_counts = {int(n) for n in _COUNT.findall(text) if int(n) > 4}
        self.example_values = pool_of(" ".join(f"{e.good} {e.bad}" for e in examples))
        self.result = WriteResult()
        self.targets: dict[str, list[dict]] = {}
        self.reasons: dict[str, str] = {}
        self.unmatched: set[str] = set()
        self._family_cache: dict[str, list[str]] = {}
        self.examined: dict[str, list[str]] = {}
        self.done = self.total = 0

    # --- çalıştırma --------------------------------------------------------
    def run(self) -> WriteResult:
        try:
            self._run_jobs(self._match_jobs())
            self._run_jobs(self._second_look_jobs())
            jobs = self._write_jobs()
            self._run_jobs(jobs)
            self._run_jobs(self._general_jobs() + [self._document_job()])
            self._add_environment()
            self._run_jobs(self._fill_jobs())
            self._run_jobs([self._acronym_job()])
        except Cancelled:
            self.result.cancelled = True
            self.result.notes.append("Durduruldu. Biten başlıklar saklandı; yeniden başlatınca kaldığı yerden sürer.")
        self._finish()
        return self.result

    def _run_jobs(self, jobs: list[_Job]) -> None:
        self.total += len(jobs)
        failed = self._pass(jobs)
        for wait in RETRY_WAITS:
            if not failed:
                return
            self.log(f"{len(failed)} iş {wait} sn sonra yeniden denenecek: " + ", ".join(j.name for j, _e in failed))
            for _ in range(wait):
                if self.cancelled():
                    raise Cancelled
                self.sleep(1)
            failed = self._pass([j for j, _e in failed], again=True)
        for job, error in failed:
            self.result.failures.append(f"{job.name}: {error}")

    def _pass(self, jobs: list[_Job], again: bool = False) -> list[tuple[_Job, str]]:
        failed, todo = [], list(jobs)
        while todo:
            job = todo.pop(0)
            if self.cancelled():
                raise Cancelled
            self.progress(self.done, self.total)
            try:
                job.run()
            except EmptyAnswer as exc:
                parts = job.split() if job.split else []
                if len(parts) > 1:
                    self.log(f"{job.name}: model cevap yazmadı, iş {len(parts)} parçaya bölündü")
                    self.total += len(parts) - 1
                    todo = parts + todo
                    continue
                failed.append((job, str(exc)))
                self.log(f"✗ {job.name}: {exc}")
                continue
            except LLMError as exc:
                if exc.status in FATAL or not self.client.model.api_url:
                    raise                                              # adres/anahtar yanlış: tekrar denemek boşuna
                failed.append((job, str(exc)))
                self.log(f"✗ {job.name}: {exc}")
                continue
            self.done += 1
            self.log(f"✓ {job.name}")
        self.progress(self.done, self.total)
        return failed

    def _ask(self, system: str, payload: dict, check) -> tuple[dict, list[str]]:
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}]
        m = self.client.model
        key = hashlib.sha256(json.dumps([prompts.PROMPT_VERSION, m.api_url, m.model_name, messages],
                                        ensure_ascii=False).encode()).hexdigest()[:32]
        path = self.cache_dir / f"{key}.json" if self.cache_dir else None
        if path and path.is_file():
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                return saved["answer"], saved["errors"]
            except (OSError, ValueError, KeyError):
                pass
        answer, errors = ask_json(self.client, messages, check, self.tokens, self.cancelled)
        if path:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({"answer": answer, "errors": errors}, ensure_ascii=False), encoding="utf-8")
            except OSError as exc:
                self.log(f"Kayıt yazılamadı: {exc}")
        return answer, errors

    @property
    def budget(self) -> int:
        """İstek için token: pencere × oran; cevap payı ayrıca pencereye sığmalı."""
        m = self.client.model
        return max(min(int(m.context_window * INPUT_RATIO), m.context_window - m.max_output_tokens) - 3_000, 1_500)

    def _fits(self, payload) -> bool:
        return self.tokens.of(json.dumps(payload, ensure_ascii=False, separators=(",", ":"))) <= self.budget

    # --- karta genel bakış -------------------------------------------------
    def overview(self, level: int = 0) -> dict:
        """Kural eşleştirme girdisi. ``level`` arttıkça kısalır (büyük kart)."""
        f = self.facts
        blocks = []
        for b in self.board.blocks:
            ics = [c for r in b.get("components") or [] if (c := f.parts.get(str(r)))
                   and c.get("category") in ("ic", "discrete") and c.get("populated", True)]
            entry = {"id": b.get("block_id"), "name": b.get("name"), "kind": b.get("kind"), "function": b.get("function")}
            if level < 2:
                entry["summary"] = str(b.get("summary") or "")[:800 if level == 0 else 250]
            entry["parts"] = [" | ".join(str(x) for x in (c["refdes"], c.get("mpn"), c.get("type") or c.get("description"),
                                                          str(c.get("datasheet_purpose") or "")[:160] if level == 0 else None) if x)
                              for c in ics]
            blocks.append(entry)
        controls = []
        for c in f.parts.values():
            for p in c.get("control_pins") or []:
                ext = f.external.get(str(p.get("net")))
                if ext or level == 0:
                    controls.append(f"{p.get('pin')} ({p.get('name')}) net {p.get('net')}, durum {p.get('state')}"
                                    + (f", konnektör {', '.join(ext[:3])}" if ext else ", konnektöre çıkmıyor"))
        out = {"board": self.board.name, "blocks": blocks, "rails": f.rail_facts(),
               "grounds": f.ground_facts(),
               "external_nets": {n: v[:3] for n, v in sorted(f.external.items(), key=lambda x: natural(x[0]))},
               "control_pins": controls, "input_data": self.input_data,
               "computed": [line for ref in f.parts for line in f.computed(ref)]}
        if level >= 3:
            out["external_nets"] = {n: v[:1] for n, v in out["external_nets"].items() if "$" not in n}
            out.pop("computed")
        return out

    def _overview_fitting(self, extra) -> dict:
        for level in range(4):
            view = self.overview(level)
            if self._fits([view, extra]):
                break
        else:
            self.result.notes.append("Kart özeti girdi bütçesini aşıyor; Ayarlar'da bağlam penceresini kontrol edin.")
        if level:
            note = "Kart büyük olduğu için kural eşleştirmede blok özetleri kısaltıldı."
            if note not in self.result.notes:
                self.result.notes.append(note)
        return view

    # --- 1. eşleştirme -----------------------------------------------------
    def _match_jobs(self) -> list[_Job]:
        return [self._match_job(self.rules[i:i + RULES_PER_MATCH]) for i in range(0, len(self.rules), RULES_PER_MATCH)]

    def _family_parts(self, rule: Rule) -> list[str]:
        """Kuralın arayüzüyle ilgili entegre ve ayrık parçalar."""
        e = rule.example
        topic = fold(f"{e.interface} {e.section}")
        words = next((w for key, w in _FAMILY if re.search(key, fold(e.interface or e.section))), None) \
            or next((w for key, w in _FAMILY if re.search(key, topic)), None) \
            or "|".join(re.escape(w) for w in re.findall(r"[a-z0-9]{4,}", topic)) or "$^"
        if words not in self._family_cache:
            names = {str(c): f"{b.get('name')} {b.get('function')}" for b in self.board.blocks for c in b.get("components") or []}
            self._family_cache[words] = [ref for ref, c in sorted(self.facts.parts.items(), key=lambda x: natural(x[0]))
                                         if c.get("category") in ("ic", "discrete") and c.get("populated", True) and not self.facts.is_short(ref)
                                         and re.search(words, fold(" ".join(str(x) for x in (
                                             c.get("type"), c.get("description"), c.get("datasheet_purpose"), names.get(ref),
                                             *(f"{self.facts.pin_name(ref, p)} {p.get('net')}" for p in c.get("pins") or [])))))]
        return self._family_cache[words]

    def _second_look_jobs(self) -> list[_Job]:
        """Özetten "karşılığı yok" denen kurallar, o arayüzün parçalarının bütün datasheet bilgisiyle yeniden sorulur. Arayüzün
        kartta hiç parçası yoksa sorulmaz."""
        groups: dict[tuple[str, ...], list[Rule]] = {}
        for r in self.rules:
            if r.id not in self.unmatched and not self.targets.get(r.id) and (parts := self._family_parts(r)):
                groups.setdefault(tuple(parts), []).append(r)
        jobs = []
        for parts, rules in groups.items():
            for k in range(0, len(rules), RULES_PER_MATCH):
                asked, left = rules[k:k + RULES_PER_MATCH], list(parts)
                extra = [self.overview(3), [r.payload() for r in asked]]
                while left:                                      # sığmayan parçalar atılmaz, ayrı istekte sorulur
                    got = self._evidence(left[:DETAIL_PARTS], extra)
                    if got:
                        jobs.append(self._match_job(asked, list(got)))
                    left = left[left.index(list(got)[-1]) + 1:] if got else left[DETAIL_PARTS:]
        return jobs

    def _match_job(self, rules: list[Rule], parts: list[str] | None = None) -> _Job:
        def run():
            open_rules = [r for r in rules if not (parts and self.targets.get(r.id))]      # önceki parça grubunda bulunmuş olabilir
            if not open_rules:
                return
            items = [r.payload() for r in open_rules]
            if parts:
                evidence = self._evidence(parts, [self.overview(3), items])
                view = {**self._overview_fitting([items, evidence]), "datasheets": evidence}
            else:
                view = self._overview_fitting(items)
            answer, _errors = self._ask(prompts.MATCH_DETAIL if parts else prompts.MATCH, {**view, "rules": items},
                                        lambda a: self._check_match(a, open_rules))
            found = {str(x.get("id")): x for x in answer.get("rules") or [] if isinstance(x, dict)}
            for r in open_rules:
                x = found.get(r.id)
                if x is None:
                    if not parts:
                        self.unmatched.add(r.id)
                    continue
                if parts and x.get("applies") != "yes":
                    seen = self.examined.setdefault(r.id, [])
                    seen += [p for p in parts if p not in seen]
                    x = {**x, "reason": f"{x.get('reason') or ''} (İncelenen datasheet: {', '.join(seen)})".strip()}
                self.unmatched.discard(r.id)
                self.reasons[r.id] = str(x.get("reason") or "")
                targets = [t for t in x.get("targets") or [] if isinstance(t, dict) and self._refs(t)]
                self.targets[r.id] = targets if x.get("applies") == "yes" else []
                if x.get("applies") == "yes" and not targets:
                    self.reasons[r.id] = "Model uygulanır dedi ama kartta dayanak gösteremedi: " + self.reasons[r.id]

        def split():
            half = len(rules) // 2
            return [self._match_job(rules[:half], parts), self._match_job(rules[half:], parts)] if half else []
        if not parts:
            for r in rules:
                self.unmatched.add(r.id)
        return _Job(f"{'Datasheet incelemesi' if parts else 'Kural eşleştirme'} {rules[0].id}-{rules[-1].id}"
                    + (f" ({parts[0]}…)" if parts else ""), run, split)

    def _refs(self, target: dict) -> list[str]:
        return [str(r) for r in target.get("refs") or [] if self.facts.exists(str(r))]

    def _check_match(self, answer: dict, rules: list[Rule]) -> list[str]:
        items = {str(x.get("id")): x for x in answer.get("rules") or [] if isinstance(x, dict)}
        errors = [f"rule {r.id} is missing" for r in rules if r.id not in items]
        blocks = {b.get("block_id") for b in self.board.blocks}
        for rid, x in items.items():
            if x.get("applies") not in ("yes", "no"):
                errors.append(f"{rid}: applies must be yes or no")
            if x.get("applies") != "yes":
                continue
            if not x.get("targets"):
                errors.append(f"{rid}: applies is yes but targets is empty")
            for t in x.get("targets") or []:
                errors += [f"{rid}: '{r}' does not exist on the board" for r in t.get("refs") or [] if not self.facts.exists(str(r))]
                errors += [f"{rid}: block '{b}' does not exist" for b in t.get("blocks") or [] if b not in blocks]
                if not t.get("refs"):
                    errors.append(f"{rid}: target '{t.get('subject')}' has no refs")
        return errors

    # --- yerleştirme -------------------------------------------------------
    def _section_for(self, rule: Rule, target: dict) -> Section | None:
        """Excel'deki bölüm BRS başlığıysa orası; konnektörden giren güç 2.2; kalanı devrenin bulunduğu blok başlığı."""
        name = fold(rule.example.section)
        for s in self.outline:
            if s.include and s.source and (name in (fold(s.title), fold(f"{s.number} {s.title}"))
                                           or re.match(rf"{re.escape(s.number)}\.?\s+\D", name) and not s.functional):
                if not s.functional:
                    return s
        if target.get("input_power") is True:
            return next(s for s in self.outline if s.number == POWER_SECTION)
        blocks = [str(b) for b in target.get("blocks") or []]
        for ref in self._refs(target):                                  # model blok yazmadıysa dayanağın bloğu
            c = self.facts.parts.get(ref) or self.facts.parts.get(ref.rpartition(".")[0])
            if c and c.get("block_id"):
                blocks.append(str(c["block_id"]))
        return next((s for b in blocks for s in self.outline if s.functional and s.include and b in s.block_ids), None)

    # --- 2. kurallarla yazım -----------------------------------------------
    def _write_jobs(self) -> list[_Job]:
        groups: dict[str, list[tuple[Rule, dict]]] = {}
        for rule in self.rules:
            for t in self.targets.get(rule.id) or []:
                s = self._section_for(rule, t)
                if s is None:
                    self.reasons[rule.id] = "Devrenin bloğu Başlıklar ekranında seçili değil. " + self.reasons.get(rule.id, "")
                    continue
                groups.setdefault(s.title, []).append((rule, t))
        jobs = []
        for s in self.outline:
            items = groups.get(s.title, [])
            ids = list(dict.fromkeys(r.id for r, _t in items))
            for i in range(0, len(ids), RULES_PER_WRITE):
                part = set(ids[i:i + RULES_PER_WRITE])
                jobs += [self._write_job(s, g) for g in self._fitting(s, [x for x in items if x[0].id in part])]
        return jobs

    def _write_input(self, section: Section, items: list[tuple[Rule, dict]]) -> tuple[list[str], list[str], dict]:
        rules = list({r.id: r for r, _t in items}.values())
        entries = [{**r.payload(), "targets": [{"subject": t.get("subject"), "refs": self._refs(t)} for q, t in items if q.id == r.id]}
                   for r in rules]
        return ([x for _r, t in items for x in self._refs(t)], [str(b) for _r, t in items for b in t.get("blocks") or []] + section.block_ids,
                {"section": f"{section.number} {section.title}", "general_style": self.style, "rules": entries})

    def _fitting(self, section: Section, items: list[tuple[Rule, dict]]) -> list[list[tuple[Rule, dict]]]:
        """Parçaların tam datasheet bilgisi tek isteğe sığmıyorsa kurallar, sonra hedefler bölünür."""
        refs, blocks, extra = self._write_input(section, items)
        ids = list(dict.fromkeys(r.id for r, _t in items))
        if len(items) < 2 or self._fits([self._context(refs, blocks, 0), extra]):
            return [items]
        half = set(ids[:len(ids) // 2])
        a, b = ([x for x in items if x[0].id in half], [x for x in items if x[0].id not in half]) if half else (
            items[:len(items) // 2], items[len(items) // 2:])
        return self._fitting(section, a) + self._fitting(section, b)

    def _write_job(self, section: Section, items: list[tuple[Rule, dict]]) -> _Job:
        rules = list({r.id: r for r, _t in items}.values())

        def run():
            refs, blocks, extra = self._write_input(section, items)
            data = self._detail(refs, blocks, extra)
            told = pool_of(" ".join(f"{r.example.guidance} {r.example.info}" for r in rules))
            pool = pool_of(json.dumps(data, ensure_ascii=False)) | (told - self.example_values)
            answer, errors = self._ask(self._system(prompts.WRITE_RULES), {**extra, "data": data},
                                       lambda a: self._check_written(a, pool, rules))
            self._collect(section, answer, pool, data, {r.id: r for r in rules})
            if errors:
                self.log(f"{section.number}: düzeltilemeyen {len(errors)} sorun madde işaretlerine yazıldı")
            for x in answer.get("skipped") or []:
                if isinstance(x, dict) and x.get("reason"):
                    self.reasons[str(x.get("rule"))] = str(x["reason"])

        def split():
            if len(rules) < 2:
                return []
            half = {r.id for r in rules[:len(rules) // 2]}
            return [self._write_job(section, [x for x in items if x[0].id in half]),
                    self._write_job(section, [x for x in items if x[0].id not in half])]
        return _Job(f"{section.number} {section.title} ({', '.join(r.id for r in rules)})", run, split)

    # --- 2b. kuralı olmayan fonksiyonel başlıklar ---------------------------
    def _general_jobs(self) -> list[_Job]:
        jobs = []
        kinds = {str(b.get("block_id")): b.get("kind") for b in self.board.blocks}
        for s in self.outline:
            if not (s.functional and s.include) or not s.block_ids:
                continue
            ruled = {r.rule for r in self.result.requirements if r.section == s.title and r.rule}
            if ruled and all(kinds.get(b) == "power" for b in s.block_ids):
                continue
            parts = [str(c) for b in self.board.blocks if str(b.get("block_id")) in s.block_ids for c in b.get("components") or []
                     if self.facts.parts.get(str(c), {}).get("category") in ("ic", "discrete", "connector")]
            jobs += [self._general_job(s, g, len(gs) > 1) for gs in [self._groups(s, parts)] for g in gs]
        return jobs

    def _groups(self, section: Section, parts: list[str]) -> list[list[str]]:
        """Tam ayrıntı tek isteğe sığmıyorsa parçalar gruplara bölünür; her grup kendi ayrıntısıyla sorulur."""
        groups, now = [], []
        for ref in parts:
            if now and not self._fits([self._context([*now, ref], section.block_ids, 0), self._style_examples()]):
                groups.append(now)
                now = []
            now.append(ref)
        return [*groups, now] if now or not groups else groups

    def _style_examples(self) -> list[dict]:
        picked = [r.payload() for r in self.rules if r.example.good and r.example.bad][:4]
        return self.style + [{k: v for k, v in p.items() if k in ("good_example", "bad_example")} for p in picked]

    def _general_job(self, section: Section, parts: list[str], part: bool) -> _Job:
        def run():
            extra = {"section": f"{section.number} {section.title}", "style_examples": self._style_examples(),
                     "already_written": [r.text for r in self.result.requirements if r.section == section.title]}
            data = self._detail(parts, section.block_ids, extra)
            pool = pool_of(json.dumps(data, ensure_ascii=False))
            answer, _errors = self._ask(self._system(prompts.WRITE_GENERAL), {**extra, "data": data},
                                        lambda a: self._check_written(a, pool, None))
            self._collect(section, answer, pool, data, {})

        def split():
            half = len(parts) // 2
            return [self._general_job(section, parts[:half], True), self._general_job(section, parts[half:], True)] if half else []
        return _Job(f"{section.number} {section.title}" + (f" ({parts[0]}…)" if part and parts else ""), run, split)

    def _system(self, template: str) -> str:
        return template.format(language=prompts.LANGUAGE[self.lang], shall=prompts.SHALL[self.lang])

    # --- ayrıntı ------------------------------------------------------------
    def _part(self, ref: str, level: int) -> dict:
        f, c = self.facts, self.facts.parts[ref]
        pins = [p for p in c.get("pins") or [] if p.get("net")]
        ohm = self.facts.ohm(ref)
        out = {"ref": ref, "resistance": fmt(ohm, "Ω") if ohm else None, "mpn": c.get("mpn"), "type": c.get("type"), "description": c.get("description"),
               "block": c.get("block_id"), "role": c.get("role")}
        reg = c.get("regulator_analysis") or {}
        if reg:
            out["converter"] = {"from": reg.get("input_net"), "to": reg.get("output_net"),
                                "output": fmt(reg.get("expected_output"), "V"), "how": reg.get("expression")}
        def pin_line(p):
            ext = f.external.get(str(p.get("net")))
            return " | ".join(str(x) for x in (
                p.get("pin"), f.pin_name(ref, p), p.get("net"),
                (p.get("effective_function") or p.get("datasheet_function")) if level < 2 else None,
                p.get("board_connection") if level < 2 and p.get("net") not in f.rails else None,
                "; ".join(f._pin_texts(ref, p))[:300] if level == 0 else None,
                f"konnektör: {', '.join(ext[:3])}" if ext else None) if x)
        if level < 3:
            out["computed"] = f.computed(ref)
            out["specs"] = f.specs(ref)
            out["pins"] = [pin_line(p) for p in pins]
        if level == 0:
            ds = f.datasheets.get(str(c.get("mpn")))
            out["datasheet"] = {k: v[:400] for k, v in f.sheet(ref).items() if k not in out["specs"] and not k.startswith("Pin ")} if c.get("category") != "passive" else None
            out["purpose"] = str((ds.purpose if ds else None) or c.get("datasheet_purpose") or "")[:1500]
            out["expected_operation"] = c.get("expected_operation")
            out["circuit"] = [{k: x.get(k) for k in ("configuration", "gain", "gain_unit", "gain_expression")}
                              for x in c.get("circuit_analysis") or []]
            out["control_pins"] = [f"{p.get('pin')} {p.get('name')}: {p.get('state')}" for p in c.get("control_pins") or []]
        return {k: v for k, v in out.items() if v not in (None, "", [], {})}

    def _context(self, refs: list[str], blocks: list[str], level: int) -> dict:
        f = self.facts
        direct = list(dict.fromkeys(p for r in refs if (p := r if r in f.parts else r.rpartition(".")[0]) in f.parts))
        nets = {r for r in refs if r in f.nets}
        signals = set(nets)                                      # dirençleri verilecek hatlar: dayanaklar ve entegre pinleri
        if level < 2:
            signals |= {str(p["net"]) for d in direct if f.parts[d].get("category") == "ic" for p in f.parts[d].get("pins") or [] if p.get("net")}
            signals |= self.limits.direct & {str(p["net"]) for b in self.board.blocks if str(b.get("block_id")) in blocks
                                             for c in b.get("components") or [] for p in f.parts.get(str(c), {}).get("pins") or []}
        for r in refs:
            part, _, pin = r.rpartition(".")
            signals |= {str(p["net"]) for p in (f.parts.get(part) or {}).get("pins") or [] if str(p.get("pin")) == pin and p.get("net")}
        rails = f.rail_facts()
        for r in rails:                                          # rayı üreten dönüştürücünün özellikleri de gerekir
            if r["net"] in nets:
                direct += [p["part"] for p in r["produced_by"] if p["part"] in f.parts and p["part"] not in direct]
        others = [str(c) for b in self.board.blocks if str(b.get("block_id")) in blocks for c in b.get("components") or []
                  if f.parts.get(str(c), {}).get("category") in ("ic", "discrete") and str(c) not in direct]
        limits = {n: x for n, x in self.limits.input_limits().items() if n in nets or level < 2}
        return {"board": self.board.name, "input_limits": limits, "input_data": self.input_data, "connected_parts": self._neighbours(blocks, level),
                "blocks": [{k: b.get(k) for k in ("block_id", "name", "function", "summary", "signal_flow")}
                           for b in self.board.blocks if str(b.get("block_id")) in blocks],
                "rails": rails, "parts": [self._part(p, level) for p in direct],
                "other_parts_in_block": [" | ".join(str(x) for x in (p, f.parts[p].get("mpn"), f.parts[p].get("type"),
                                                                      f.parts[p].get("role")) if x) for p in dict.fromkeys(others)],
                "net_connections": {n: [f"{r}.{p}" for r, p in f.net_pins[n]][:15] for n in sorted(nets) if n not in f.rails},
                "resistors": {n: r[:4] for n in sorted(signals) if n not in f.rails and (r := f.resistors(n))},
                "clock_parts": f.timing_parts(signals),
                "grounds": f.ground_facts(),
                "external_nets": {n: f.external[n][:3] for n in sorted(nets) if n in f.external}}

    def _neighbours(self, blocks: list[str], level: int) -> list[str]:
        """Bloğun arayüzünü öbür ucundan süren entegrelerin o arayüzle ilgili datasheet satırları (USB hızı işlemcinin verisindedir)."""
        f = self.facts
        names = {block_interface(b) for b in self.board.blocks if str(b.get("block_id")) in blocks} - {""}
        if level > 2 or not names:
            return []
        out = []
        for ref in self._across(blocks)[0]:
            rows = [f"{k}: {v}" for k, v in f.specs(ref).items()
                    if names & {interface_name(w) for w in re.findall(r"[A-Za-z0-9\-]+", f"{k} {v}") if w[:1].isupper()}]
            out += [f"{ref} {f.parts[ref].get('mpn') or ''}: {'; '.join(rows)}"] if rows else []
        return out

    def _across(self, blocks: list[str]) -> tuple[list[str], set[str]]:
        """Bloğun sinyal hatlarının öbür ucundaki (başka bloktaki) entegreler ve bu hatlar."""
        f, own = self.facts, {str(c) for b in self.board.blocks if str(b.get("block_id")) in blocks for c in b.get("components") or []}
        nets = {str(p["net"]) for r in own if r in f.parts for p in f.parts[r].get("pins") or [] if p.get("net")} - f.rails.keys()
        nets |= {o for n in nets for r, o in f._two_pin.get(n, []) if f.is_short(r) or (f.ohm(r) or 1e9) <= 1000}
        nets -= f.rails.keys() | f.grounds
        refs = {r for n in nets for r, _p in f.net_pins.get(n, [])} - own
        return [r for r in sorted(refs, key=natural) if f.parts[r].get("category") == "ic"], nets

    def _related(self, data: dict, refs: list[str], blocks: list[str], level: int, extra) -> dict[str, dict[str, str]]:
        """Maddenin parçasıyla birlikte çalışan parçaların datasheet'leri: aynı bloktakiler, sonra hattın öbür ucundakiler (onların
        yalnız bu hatlara bağlı pinleri). Asıl parçanın ayrıntısı kısaldıysa önce o gelir."""
        f = self.facts
        direct = list(dict.fromkeys(p for r in refs if (p := r if r in f.parts else r.rpartition(".")[0]) in f.parts))
        shown = {str(p["ref"]) for p in data["parts"]}
        own = [str(c) for b in self.board.blocks if str(b.get("block_id")) in blocks for c in b.get("components") or []]
        across, nets = self._across(blocks)
        order = [r for r in dict.fromkeys([*(direct if level else []), *(r for r in own if r not in shown), *across])
                 if r in f.parts and f.parts[r].get("category") in ("ic", "discrete") and not (r in shown and not level)]
        hidden = {r: {f"Pin {p.get('pin')} {f.pin_name(r, p)}".strip() for p in f.parts[r].get("pins") or [] if p.get("net") not in nets}
                  for r in across}
        return self._evidence(order, [data, extra], hidden)

    def _detail(self, refs: list[str], blocks: list[str], extra, related: bool = True) -> dict:
        for level in range(4):
            data = self._context(refs, blocks, level)
            if self._fits([data, extra]):
                break
        else:
            data["rails"] = [r for r in data["rails"] if r["net"] in refs]
            data["other_parts_in_block"] = []
        if level >= 2:
            self.result.notes.append(f"{extra['section']}: veri girdi bütçesine sığmadı, pin ve datasheet ayrıntısı kısaltıldı.")
        if related and (sheets := self._related(data, refs, blocks, level, extra)):
            data["related_datasheets"] = sheets
        return data

    # --- 3. denetim ----------------------------------------------------------
    def problems(self, text: str, pool) -> list[str]:
        """Maddenin metnindeki sorunlar (İngilizce: modele geri gider)."""
        out = []
        if self.lang == "en" and not re.search(r"\bshall\b", text):
            out.append('no "shall"')
        if self.lang == "tr" and not _MUST_TR.search(text):
            out.append('no "-malıdır/-melidir"')
        left = _PLACEHOLDER.findall(text) + sorted(t for t in self.placeholders if re.search(rf"(?<!\w){re.escape(t)}(?!\w)", text))
        out += [f"placeholder left: {x}" for x in left]
        out += [f"{x} is copied from the example; use this board's name" for x in sorted(self.foreign)
                if re.search(rf"(?<![\w-]){re.escape(x)}(?![\w-])", text)]
        for name, a, b in _RANGE.findall(text):
            ends = [re.compile(rf"{re.escape(name)}{i}(?!\d)") for i in (int(a), int(b))]
            if not all(any(e.match(n) for n in self.net_names) for e in ends):
                out.append(f"{name}[{a}:{b}] is not on the board")
        if self.lang == "en" and re.search(r"[ğĞşŞıİçÇöÖüÜ]", text):
            out.append("Turkish text in an English requirement")
        out += [f"ambiguous alternative: {m.group(0)}" for m in _ALTERNATIVE.finditer(text)]
        out += self.limits.withstand_problems(text)
        out += [f"vague word: {m}" for m in dict.fromkeys(_VAGUE.findall(text))]
        out += self._unknown_values(text, pool)
        prefixes = {re.match(r"[A-Za-z]+", r).group(0) for r in self.facts.parts if re.match(r"[A-Za-z]+\d", r)}
        words = set(re.findall(r"(?<![\w$/])[A-Z]{1,4}\d+(?![\w])", text))
        nets = " ".join(self.facts.nets)
        out += [f"{w} is not on the board" for w in sorted(words)
                if re.match(r"[A-Z]+", w).group(0) in prefixes and w not in self.facts.parts and w not in nets]
        if {fold(e.bad) for e in (self.sheet.examples if self.sheet else []) if e.bad} & {fold(text)}:
            out.append("text is identical to a bad example")
        return out

    def _unknown_values(self, text: str, pool) -> list[str]:
        out = []
        for q, raw, at in find_quantities(text):
            if any(m.start() <= at < m.end() for m in _EDGES.finditer(text)):
                continue
            if re.match(r"\W*(bandwidth|bant)", text[at + len(raw):], re.I) or known(q, pool) or q[0] == 0:
                continue
            why = "copied from the example" if known(q, self.example_values) else "not in the given data"
            out.append(f"value {raw} is {why}; use the board's value or TBD")
        return out

    def _check_written(self, answer: dict, pool, rules: list[Rule] | None) -> list[str]:
        items = answer.get("requirements")
        if not isinstance(items, list):
            return ['"requirements" list is missing']
        errors, seen = [], set()
        for i, x in enumerate(items, 1):
            if not isinstance(x, dict) or not str(x.get("text") or "").strip():
                errors.append(f"requirement {i}: text is missing")
                continue
            errors += [f"requirement {i}: {p}" for p in self.problems(str(x["text"]), pool)]
            basis = [str(b) for b in x.get("basis") or []]
            errors += [f"requirement {i}: basis '{b}' does not exist on the board" for b in basis if not self.facts.exists(b)]
            if not basis:
                errors.append(f"requirement {i}: basis is empty")
            if rules is not None:
                if x.get("rule") not in {r.id for r in rules}:
                    errors.append(f"requirement {i}: unknown rule '{x.get('rule')}'")
                seen.add(x.get("rule"))
        if rules is not None:
            seen |= {x.get("rule") for x in answer.get("skipped") or [] if isinstance(x, dict)}
            errors += [f"rule {r.id} is neither written nor skipped" for r in rules if r.id not in seen]
        return errors

    def _collect(self, section: Section, answer: dict, pool, data: dict, rules: dict[str, Rule]) -> None:
        have = {fold(r.text) for r in self.result.requirements}
        for x in answer.get("requirements") or []:
            text = " ".join(str(x.get("text") or "").split()) if isinstance(x, dict) else ""
            if not text or fold(text) in have:
                continue
            have.add(fold(text))
            rule = rules.get(str(x.get("rule")))
            basis = [str(b) for b in x.get("basis") or [] if self.facts.exists(str(b))]
            flags = [*([] if rule else [GENERAL_FLAG]), *self._flags(text, basis, data, pool)]
            note = str(x.get("note") or "").strip()
            self.result.requirements.append(Requirement(
                section.title, text, basis=", ".join(basis) + (f" — {note}" if note else ""), flag="; ".join(flags),
                rule=rule.id if rule else ""))

    def _flags(self, text: str, basis: list[str], data: dict, pool) -> list[str]:
        """Kullanıcının bakması gereken nedenler."""
        computed = pool_of(" ".join(line for p in data["parts"] for line in p.get("computed", []) if "hesaplanan" in line)
                           + " ".join(line for lines in self.input_data.values() for line in lines))
        specs = pool_of(" ".join(str(v) for p in data["parts"] for v in (p.get("specs") or {}).values()))
        capacity = pool_of(" ".join(self.limits.capacity(p["ref"]) for p in data["parts"]))
        flags = [TBD_FLAG] if "TBD" in text else []
        quantities = [q for q, _r, _a in find_quantities(text)]
        if self.limits.states_load(text) and any(q[1] == "A" and known(q, capacity) and not known(q, computed) for q in quantities):
            flags.append("Akım datasheet kapasitesinden türetildi, onaylayın")
        rails = {q for r in data["rails"] for q in pool_of(str(r["voltage"]))}
        if any(known(q, computed) and not known(q, specs | rails) for q in quantities):
            flags.append("Değer karttan hesaplandı, onaylayın")
            if not re.search(r"±|\+/-|TBD|toleran", text, re.I):
                flags.append("Eşiğin toleransı yazılmamış")
        named = {q for r in data["rails"] if r.get("voltage_from_name") for q in pool_of(str(r["voltage"]))}
        if any(known(q, named) and not known(q, specs) for q in quantities):
            flags.append("Gerilim hattın adından alındı (analizde yok), onaylayın")
        flags += self.limits.flags(text, basis)
        if self.example_counts & {int(n) for n in _COUNT.findall(text)}:
            flags.append("Adet örnektekiyle aynı, kontrol edin")
        left = self.problems(text, pool)
        if left:
            flags.append("Düzeltin: " + "; ".join(_tr(p) for p in left))
        if not basis:
            flags.append("Kartta dayanağı gösterilemedi")
        return flags

    # --- 2c. TBD arama turu ----------------------------------------------------
    def _fill_jobs(self) -> list[_Job]:
        """TBD kalan maddeler, ilgili parçaların bütün datasheet bilgisiyle yeniden sorulur."""
        groups: dict[str, list[Requirement]] = {}
        for q in self.result.requirements:
            if q.kind == "Requirement" and not q.table and "TBD" in q.text:
                groups.setdefault(q.section, []).append(q)

        def job(part: list[Requirement]) -> _Job:
            half = len(part) // 2
            return _Job(f"TBD arama: {part[0].section}" + (f" ({len(part)} madde)" if len(part) > 1 else ""), lambda: self._fill(part),
                        lambda: [job(part[:half]), job(part[half:])] if half else [])
        return [job(g[i:i + FILL_BATCH]) for g in groups.values() for i in range(0, len(g), FILL_BATCH)]

    def _evidence(self, refs: list[str], extra, hidden: dict[str, set[str]] | None = None) -> dict[str, dict[str, str]]:
        """Parçaların datasheet bilgisi; sığmazsa önce sayı içermeyen, sonra uzun satırlar kısalır."""
        full = {r: {k: v for k, v in self.facts.sheet(r).items() if k not in (hidden or {}).get(r, ())} for r in refs}
        for keep in (lambda v: v[:1500], lambda v: v[:500] if re.search(r"\d", v) else "", lambda v: v[:160] if find_quantities(v) else ""):
            out = {r: x for r, lines in full.items() if (x := {k: t for k, v in lines.items() if (t := keep(v))})}
            if self._fits([out, extra]):
                return out
        while out and not self._fits([out, extra]):
            out.popitem()
        return out

    def _fill(self, part: list[Requirement]) -> None:
        f = self.facts
        section = next(s for s in self.outline if s.title == part[0].section)
        names = [b for q in part for b in q.basis.split(" — ")[0].split(", ") if b]
        for q in part:
            names += [n for n in self.limits._nets_in(q.text) if n not in f.grounds]
        names = list(dict.fromkeys(names))
        nets = {n if n in f.nets else f"/{n}" for n in names} & f.nets
        joined = {m for n in nets for m in (self.limits._joined(n) if n in f.rails else {n})}
        refs = [r for r in (n if n in f.parts else n.rpartition(".")[0] for n in names) if r in f.parts]
        refs += [r for n in sorted(joined) for r, _p in f.net_pins.get(n, []) if len(f.net_pins[n]) <= 40 or f.parts[r].get("block_id") in section.block_ids]
        refs += [str(p["part"]) for r in f.rail_facts() if r["net"] in joined for p in r["produced_by"]]
        refs = [r for r in dict.fromkeys(refs) if r in f.parts and f.parts[r].get("category") in ("ic", "discrete")][:15]
        items = [{"id": f"T{n}", "text": q.text, "basis": q.basis} for n, q in enumerate(part, 1)]
        extra = {"section": f"{section.number} {section.title}", "requirements": items}
        data = self._detail([*names, *refs[:8]], section.block_ids, extra, related=False)
        evidence = self._evidence(refs, [data, extra])
        computed = [line for r in refs for line in f.computed(r)]
        given = {**extra, "datasheets": evidence, "computed": computed, "input_data": self.input_data, "board_data": data}
        if not self._fits(given):
            given["board_data"] = {k: data[k] for k in ("rails", "resistors", "connected_parts", "clock_parts") if k in data}
        pool = pool_of(json.dumps(given | {"requirements": []}, ensure_ascii=False)) | pool_of(" ".join(q.text for q in part))
        derived = " ".join(computed + [x for lines in self.input_data.values() for x in lines])

        def supported(value: str, ref: str, field: str) -> bool:
            wanted = [q for q, _r, _a in find_quantities(value)]
            source = pool_of(derived) if re.search(r"computed|input_data|hesap", field, re.I) else pool_of(
                " ".join(f.sheet(ref).values()) + " " + " ".join(f.computed(ref)) if ref in f.parts else "")
            return all(known(q, source) for q in wanted)

        def check(a):
            got = {str(x.get("id")): x for x in a["requirements"]}
            errors = [f"{i['id']} is missing" for i in items if i["id"] not in got]
            for n, q in enumerate(part, 1):
                x = got.get(f"T{n}")
                if x is None:
                    continue
                text = str(x.get("text") or "")
                before = set(self.problems(q.text, pool))
                errors += [f"T{n}: {p}" for p in self.problems(text, pool) if p not in before]
                if text.count("TBD") > q.text.count("TBD"):
                    errors.append(f"T{n}: more TBD than before")
                fewer = q.text.count("TBD") - text.count("TBD")
                if fewer > 0 and not x.get("filled") and not x.get("dropped"):
                    errors.append(f"T{n}: name the source of every filled value in \"filled\"")
                for y in x.get("filled") or []:
                    if not supported(str(y.get("value") or ""), str(y.get("part") or ""), str(y.get("field") or "")):
                        errors.append(f"T{n}: {y.get('value')} is not in the data of {y.get('part')} ({y.get('field')}); use the real source or TBD")
            return errors
        answer, _errors = self._ask(self._system(prompts.FILL_TBD), given, check)
        for x in answer.get("requirements") or []:
            m = re.fullmatch(r"T(\d+)", str(x.get("id")) if isinstance(x, dict) else "")
            if m and 0 < int(m.group(1)) <= len(part):
                self._apply_fill(part[int(m.group(1)) - 1], x, supported, data, pool)

    def _apply_fill(self, q: Requirement, x: dict, supported, data: dict, pool) -> None:
        text = " ".join(str(x.get("text") or "").split())
        filled = [y for y in x.get("filled") or [] if isinstance(y, dict)]
        dropped = [str(d) for d in x.get("dropped") or [] if d]
        good = bool(text) and text.count("TBD") <= q.text.count("TBD") and set(self.problems(text, pool)) <= set(self.problems(q.text, pool)) \
            and all(supported(str(y.get("value") or ""), str(y.get("part") or ""), str(y.get("field") or "")) for y in filled) \
            and (text.count("TBD") == q.text.count("TBD") or bool(filled or dropped))
        notes = []
        if good and text != q.text:
            old = [] if q.rule else [GENERAL_FLAG]
            q.text = text
            basis = [b for b in q.basis.split(" — ")[0].split(", ") if b]
            basis += [str(y["part"]) for y in filled if y.get("part") in self.facts.parts and y["part"] not in basis]
            q.flag = "; ".join([*old, *self._flags(text, basis, data, pool)] + (["TBD datasheet'ten dolduruldu, kaynağını kontrol edin"] if filled else []))
            note = q.basis.partition(" — ")[2]
            q.basis = ", ".join(basis) + (f" — {note}" if note else "")
            notes += [f"{y.get('value')}: " + " ".join(str(y[k]) for k in ("part", "field") if y.get(k)) for y in filled]
            notes += [f"Verisi olmadığı için çıkarılan koşul: {d}" for d in dropped]
        if "TBD" in q.text:
            why = [f"{y.get('what')} ({WHY.get(y.get('why'), 'veri yok')}{': ' + str(y['part']) if y.get('why') == 'datasheet' and y.get('part') else ''})"
                   for y in x.get("open") or [] if isinstance(y, dict) and y.get("what")]
            if why:
                q.flag = q.flag.replace(TBD_FLAG, "TBD: " + ", ".join(why))
        if notes:
            q.basis += (". " if " — " in q.basis else " — ") + "Kaynak: " + "; ".join(notes)

    def _add_environment(self) -> None:
        """4. bölüm: entegrelerin ortak çalışma sıcaklığı (kodla)."""
        found, section = self.derived.temperature(), next((s for s in self.outline if s.number == "4" and s.include), None)
        if not found or section is None or any(q.section == section.title for q in self.result.requirements):
            return
        low, high, missing = found
        self.result.requirements.append(Requirement(
            section.title, f"Kart, {low} °C ile {'+' if high > 0 else ''}{high} °C ortam sıcaklığı aralığında çalışmalıdır." if self.lang == "tr" else
            f"The board shall operate over an ambient temperature range of {low} °C to {'+' if high > 0 else ''}{high} °C.",
            basis="Entegrelerin datasheet çalışma sıcaklıklarının ortak aralığı", flag="Parçaların ortak aralığından türetildi, onaylayın"
            + (f"; sıcaklık verisi olmayan: {', '.join(missing[:8])}" + (f" (+{len(missing) - 8})" if len(missing) > 8 else "") if missing else "")))

    # --- giriş metinleri ve kısaltmalar --------------------------------------
    def _document_job(self) -> _Job:
        def run():
            view = self._overview_fitting([])
            view.pop("control_pins", None)
            pool = pool_of(json.dumps(view, ensure_ascii=False))

            def check(a):
                errors = [f"{k} is missing" for k in ("purpose", "scope", "architecture") if not str(a.get(k) or "").strip()]
                return errors + [f"{k}: {p}" for k in ("purpose", "scope", "architecture")
                                 for p in self._unknown_values(str(a.get(k) or ""), pool)]
            answer, _errors = self._ask(self._system(prompts.WRITE_DOCUMENT), view, check)
            for key, number in (("purpose", "1.1"), ("scope", "1.2"), ("architecture", "3.1")):
                text = str(answer.get(key) or "").strip()
                section = next(s for s in self.outline if s.number == number)
                if text:
                    left = self._unknown_values(text, pool)
                    self.result.requirements.append(Requirement(
                        section.title, text, kind="Information", basis="Şematik analiz özeti",
                        flag="Düzeltin: " + "; ".join(_tr(p) for p in left) if left else ""))
        return _Job("Giriş ve mimari metinleri", run)

    def _acronym_job(self) -> _Job:
        def run():
            nets = {n.lstrip("/") for n in self.facts.nets} - {"MDC", "MDIO", "CAN", "SPI", "I2C", "USB", "JTAG"}
            text = " ".join(r.text for r in self.result.requirements)
            words = {"MIL-STD"} if "MIL-STD" in text else set()
            text = re.sub(r"\b(?:MIL-STD|RS|ARINC)-\d+\w*", lambda m: "ARINC" if m.group(0).startswith("ARINC") else " ", text)
            words |= set(re.findall(r"(?<![\w$+\-/.])[A-Z][A-Z0-9]{1,6}(?![\w$])", text))
            words -= set(re.findall(r"[A-Z0-9]+", self.board.name))
            terms = sorted((words | {"BRS"}) - nets - set(self.facts.parts) - {"TBD"})
            answer, _errors = self._ask(prompts.WRITE_ACRONYMS.format(language=prompts.LANGUAGE[self.lang]), {"terms": terms},
                                        lambda a: [] if isinstance(a.get("acronyms"), list) else ['"acronyms" list is missing'])
            rows = [[str(x["term"]), str(x.get("meaning") or "TBD")] for x in answer["acronyms"]
                    if isinstance(x, dict) and x.get("term") in terms]
            if rows:
                head = ["Kısaltma", "Açıklama"] if self.lang == "tr" else ["Acronym", "Definition"]
                title = next(s.title for s in self.outline if s.number == "1.4")
                self.result.requirements.append(Requirement(
                    title, f'Belgede kullanılan kısaltmalar "{title}" tablosundadır.' if self.lang == "tr" else
                    f'The acronyms used in this document are listed in the table "{title}".', kind="Information", basis="Yazılan maddeler",
                    caption=title, table=[head, *sorted(rows)], flag="Açılımları kontrol edin"))
        return _Job("Kısaltmalar", run)

    # --- sonuç ----------------------------------------------------------------
    def _finish(self) -> None:
        r = self.result
        written = {}
        for q in r.requirements:
            if q.rule:
                written.setdefault(q.rule, []).append(q.section)
        for rule in self.rules:
            done = written.get(rule.id, [])
            reason = self.reasons.get(rule.id, "")
            if done:
                r.rules.append(RuleResult(rule, "written", reason, list(dict.fromkeys(done)), len(done)))
            elif rule.id in self.unmatched or self.targets.get(rule.id) and any(re.search(rf"\b{rule.id}\b", f) for f in r.failures):
                r.rules.append(RuleResult(rule, "failed", "Durduruldu" if r.cancelled else "Model cevabı alınamadı"))
            elif r.cancelled and self.targets.get(rule.id):
                r.rules.append(RuleResult(rule, "failed", "Durduruldu"))
            else:
                r.rules.append(RuleResult(rule, "skipped", reason or "Aynı madde başka bir kuralla yazıldı"))
        for i, j in near_duplicates(r.requirements):
            q = r.requirements[j]
            q.flag = "; ".join(x for x in (q.flag, f"Şu maddeyle benzer, birini çıkarın: \"{r.requirements[i].text[:70]}…\"") if x)
        left = [q for q in r.requirements if q.kind == "Requirement" and "TBD" in q.text]
        r.tbd = len(left)
        r.notes += [f"TBD kalan: {q.text[:90]}… [{q.flag}]" for q in left]
        missing = {} if r.cancelled else self.limits.uncovered(r.requirements)
        r.uncovered = sum(len(v) for v in missing.values())
        r.notes += [f"Hiçbir maddede geçmeyen hatlar, {ref}: {', '.join(nets)}" for ref, nets in missing.items()]
        order = {s.title: i for i, s in enumerate(self.outline)}
        r.requirements = interface_requirements(self.board, self.lang) + r.requirements
        r.requirements.sort(key=lambda q: order.get(q.section, len(order)))


_TR = (("ambiguous alternative:", "iki anlamlı eylem:"), ("allows only up to", "en fazla şu gerilime dayanıyor:"),
       ("allows reverse voltage only up to", "ters gerilimde en fazla şuna dayanıyor:"), ("placeholder left:", "yer tutucu kaldı:"), ("vague word:", "belirsiz ifade:"), ("is not on the board", "kartta yok"),
       ("is copied from the example; use this board's name", "örnekteki ad"), ("Turkish text in an English requirement", "Türkçe metin kalmış"),
       ("text is identical to a bad example", "kötü örnekle aynı"), ('no "shall"', '"shall" yok'),
       ('no "-malıdır/-melidir"', '"-malıdır" yok'),
       ("copied from the example; use the board's value or TBD", "örnekten kopyalanmış olabilir"),
       ("not in the given data; use the board's value or TBD", "kartın verisinde yok"), ("value ", ""), (" is ", " "))


def _tr(problem: str) -> str:
    for a, b in _TR:
        problem = problem.replace(a, b)
    return problem
