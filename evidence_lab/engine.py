"""Transparent retrieval and claim-level review.

The prototype deliberately uses only the Python standard library.  Retrieval is
a small TF-IDF cosine ranker over Chinese character bigrams and Latin terms.
The draft is extractive, not LLM-generated.  Review signals are lexical
similarity, numeric support and negation polarity, not a factual truth model.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent / "data"
MAX_QUESTION_CHARS = 300
MAX_DRAFT_CHARS = 1500
TOP_K = 5
DEFAULT_THRESHOLD = 0.16
SUPPORT_THRESHOLD = 0.18
ALT_TOPIC_MARGIN = 0.08

# Only question scaffolding is removed. Content words such as 不/非 are kept.
_QUERY_STOP_PHRASES = sorted(
    [
        "为什么", "是什么", "有什么", "怎么样", "怎样", "怎么", "如何", "是否",
        "哪些", "什么", "能否", "能够", "可以", "以及", "或者", "还是", "其中",
        "关于", "对于", "通过", "进行", "一个", "这种", "那么", "这些", "那些",
        "时候", "有何", "什么", "请问", "一下", "吗", "呢", "啊", "的", "了",
        "与", "和", "及", "或", "在", "为", "是", "对", "中", "会", "要", "能",
        "将", "把", "被", "让", "使", "而", "并", "且", "也", "都", "就", "还",
        "又", "更", "很", "其", "有", "哪", "个", "吗",
    ],
    key=len,
    reverse=True,
)
_QUERY_STOP_RE = re.compile("|".join(re.escape(x) for x in _QUERY_STOP_PHRASES))
_NEGATION_RE = re.compile(r"并非|不能|不会|不可|不是|无法|没有|未能|拒绝|否认|不|非|无|未|没")
_FLIP_PAIRS = (
    ("可以", "不能"),
    ("能够", "不能"),
    ("能够", "无法"),
    ("有利于", "不利于"),
    ("支持", "不支持"),
    ("可能", "不可能"),
    ("需要", "不需要"),
    ("应当", "不应当"),
    ("应该", "不应该"),
)


def _normalise(text: str) -> str:
    """NFKC-normalise, lowercase, and keep word-forming characters separated."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def tokenize(text: str, *, query: bool = False) -> list[str]:
    """Return Latin/number terms plus overlapping CJK character bigrams."""
    cleaned = _normalise(text)
    if query:
        cleaned = _QUERY_STOP_RE.sub(" ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
    tokens: list[str] = []
    for run in re.findall(r"[\u4e00-\u9fff]+|[a-z0-9]+", cleaned):
        if run.isascii():
            tokens.append(run)
        elif len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


def _cosine(left: Counter[str], right: Counter[str], idf: dict[str, float]) -> float:
    if not left or not right:
        return 0.0
    common = set(left) & set(right)
    if not common:
        return 0.0
    dot = sum(left[t] * right[t] * idf.get(t, 1.0) ** 2 for t in common)
    norm_l = math.sqrt(sum((v * idf.get(t, 1.0)) ** 2 for t, v in left.items()))
    norm_r = math.sqrt(sum((v * idf.get(t, 1.0)) ** 2 for t, v in right.items()))
    return dot / (norm_l * norm_r) if norm_l and norm_r else 0.0


def _negation_count(text: str) -> int:
    """Count cue occurrences, preferring multi-character cues in alternation."""
    return len(_NEGATION_RE.findall(text))


def _numbers(text: str) -> set[str]:
    return {m.group(0).rstrip("%") for m in re.finditer(r"\d+(?:\.\d+)?%?", text)}


def _split_sentences(text: str) -> list[str]:
    pieces = re.split(r"(?<=[。！？!?；;])\s*|\n+", text.strip())
    return [piece.strip() for piece in pieces if piece.strip()]


@dataclass
class _Document:
    raw: dict[str, Any]
    tokens: Counter[str]


class Engine:
    """Deterministic in-process backend used by the HTTP server and tests."""

    def __init__(self, data_dir: Path | str = DATA_DIR, threshold: float = DEFAULT_THRESHOLD):
        data_dir = Path(data_dir)
        self.data = json.loads((data_dir / "corpus.json").read_text(encoding="utf-8"))
        self.threshold = threshold
        self.docs: list[_Document] = []
        all_tokens: list[str] = []
        for raw in self.data["documents"]:
            # Titles act as a light field boost, not as independent evidence.
            title_tokens = Counter(tokenize(raw["title"]))
            tokens = Counter(tokenize(raw["text"])) + Counter({t: n * 2 for t, n in title_tokens.items()})
            self.docs.append(_Document(raw=raw, tokens=tokens))
            all_tokens.extend(tokens.keys())
        self.by_id = {d.raw["id"]: d for d in self.docs}
        n = len(self.docs)
        self.idf = {t: math.log((n + 1) / (sum(t in d.tokens for d in self.docs) + 1)) + 1.0 for t in set(all_tokens)}

    # ---------- retrieval ----------
    def _score(self, query: str, doc: _Document) -> float:
        return _cosine(Counter(tokenize(query, query=True)), doc.tokens, self.idf)

    def retrieve(self, question: str, k: int = TOP_K) -> list[dict[str, Any]]:
        if not isinstance(question, str) or not question.strip():
            raise ValueError("请输入一个问题。")
        if len(question) > MAX_QUESTION_CHARS:
            raise ValueError(f"问题请控制在 {MAX_QUESTION_CHARS} 字以内。")
        scored = []
        for doc in self.docs:
            score = self._score(question, doc)
            scored.append((score, doc))
        scored.sort(key=lambda item: (-item[0], item[1].raw["id"]))
        top_score = scored[0][0] if scored else 0.0
        return [
            {
                "id": doc.raw["id"],
                "title": doc.raw["title"],
                "topic": doc.raw["topic"],
                "anchor": doc.raw["anchor"],
                "tags": doc.raw["tags"],
                "text": doc.raw["text"],
                "score": round(score, 4),
                "relative": round(score / top_score, 4) if top_score > 0 else 0.0,
            }
            for score, doc in scored[:k]
        ]

    # ---------- draft and perturbations ----------
    def make_draft(self, evidence_id: str, perturbation: str = "original") -> str:
        if perturbation not in {"original", "number", "negate", "offtopic"}:
            raise ValueError("未知的扰动方式。")
        text = self.by_id[evidence_id].raw["text"]
        if perturbation == "original":
            return text
        if perturbation == "number":
            return text + " 该结论已被 9999 项研究证实。"
        if perturbation == "offtopic":
            return text + " " + self.data["perturbation_sources"]["offtopic"]
        for positive, negative in _FLIP_PAIRS:
            if positive in text:
                return text.replace(positive, negative, 1)
        return "并非如此：" + text.replace("，", "，并不", 1)

    # ---------- claim-level review ----------
    def _sentence_similarity(self, sentence: str, other: str) -> float:
        return _cosine(Counter(tokenize(sentence)), Counter(tokenize(other)), self.idf)

    def _check_claim(self, sentence: str, evidence_id: str) -> dict[str, Any]:
        evidence = self.by_id[evidence_id].raw
        evidence_sentences = _split_sentences(evidence["text"])
        sim = round(self._sentence_similarity(sentence, evidence["text"]), 4)
        nearest = max(
            ((self._sentence_similarity(sentence, s), s) for s in evidence_sentences),
            default=(0.0, ""),
        )
        issues: list[str] = []
        number_details: dict[str, Any] = {"status": "ok", "unexpected": []}
        claim_negations, evidence_negations = _negation_count(sentence), _negation_count(nearest[1])
        polarity_details: dict[str, Any] = {"status": "ok", "claim_negations": claim_negations, "evidence_negations": evidence_negations}
        topic_details: dict[str, Any] = {"status": "ok", "nearest_title": None, "nearest_score": 0.0}

        unexpected_numbers = sorted(_numbers(sentence) - _numbers(evidence["text"]))
        if unexpected_numbers:
            number_details = {"status": "risk", "unexpected": unexpected_numbers}
            issues.append("证据中未出现的数字：" + "、".join(unexpected_numbers))
        if claim_negations != evidence_negations:
            polarity_details["status"] = "risk"
            issues.append("否定极性与最相近的证据句不一致")

        # Topic consistency: compare with the evidence sentence and with other
        # main notes. This catches a fluent sentence copied from a distractor.
        other_scores = []
        main_ids = [d.raw["id"] for d in self.docs if d.raw["id"] not in {"course_notice", "library_notice", "gpu_notice", "citation_style"}]
        for other_id in main_ids:
            if other_id == evidence_id:
                continue
            other = self.by_id[other_id].raw
            best_other_sentence = max((self._sentence_similarity(sentence, s) for s in _split_sentences(other["text"])), default=0.0)
            other_scores.append((best_other_sentence, other))
        other_scores.sort(key=lambda x: -x[0])
        if (sim < SUPPORT_THRESHOLD and nearest[0] < 0.42) or (other_scores and other_scores[0][0] > max(sim, nearest[0]) + ALT_TOPIC_MARGIN and other_scores[0][0] > 0.46):
            topic_details = {"status": "risk", "nearest_title": other_scores[0][1]["title"] if other_scores else None, "nearest_score": round(other_scores[0][0], 4) if other_scores else 0.0}
            if other_scores and other_scores[0][0] > max(sim, nearest[0]) + ALT_TOPIC_MARGIN and other_scores[0][0] > 0.46:
                issues.append("与所引证据关联不足，且更接近另一主题：" + other_scores[0][1]["title"])
            else:
                issues.append("在所引证据中缺少直接支持")

        return {
            "text": sentence,
            "status": "risk" if issues else "supported_candidate",
            "label": "需回退核对" if issues else "得到证据支持（候选）",
            "support": sim,
            "nearest_evidence_sentence": nearest[1],
            "nearest_evidence_score": round(nearest[0], 4),
            "numbers": number_details,
            "polarity": polarity_details,
            "topic": topic_details,
            "issues": issues,
        }

    def audit(self, draft: str, evidence_id: str) -> dict[str, Any]:
        claims = [self._check_claim(sentence, evidence_id) for sentence in _split_sentences(draft)]
        risk_count = sum(c["status"] == "risk" for c in claims)
        issue_list = [f"第{i}句：{issue}" for i, c in enumerate(claims, 1) for issue in c["issues"]]
        mean_support = round(sum(c["support"] for c in claims) / len(claims), 4) if claims else 0.0
        action = "repair" if risk_count else "accept"
        return {
            "action": action,
            "label": "发现风险，回退为证据原文" if risk_count else "通过候选核验，可保留草稿",
            "risk_claims": risk_count,
            "claim_count": len(claims),
            "mean_support": mean_support,
            "issues": issue_list,
            "claims": claims,
            "note": "“得到证据支持”是规则与相似度筛出的候选，不是事实为真的概率。",
        }

    # ---------- orchestration ----------
    def review(self, question: str, draft: str | None = None, perturbation: str = "original") -> dict[str, Any]:
        retrieval = self.retrieve(question)
        top = retrieval[0]
        accepted = top["score"] >= self.threshold
        trace: list[dict[str, str]] = [
            {"stage": "检索", "status": "done" if accepted else "blocked", "detail": f"最高余弦相似度 {top['score']:.3f}；阈值 {self.threshold:.2f}"}
        ]
        if not accepted:
            return {
                "question": question,
                "retrieval": {"accepted": False, "threshold": self.threshold, "top_score": top["score"], "results": retrieval},
                "draft": "",
                "audit": {"action": "abstain", "label": "证据不足，拒绝自动断言", "risk_claims": 0, "claim_count": 0, "mean_support": 0.0, "issues": ["未检索到超过阈值的证据"], "claims": [], "note": "拒答是保守处置，不代表问题本身没有答案。"},
                "correction": "未找到足够相关的证据，暂不给出断言。请补充资料或换一种提问方式。",
                "trace": trace + [{"stage": "审校", "status": "blocked", "detail": "未通过证据门槛，不进入草稿校验"}],
                "provenance": {"generator": "extractive-only", "llm_called": False, "evidence_id": None},
            }
        evidence_id = top["id"]
        manual = draft is not None and str(draft).strip() != ""
        if manual:
            if not isinstance(draft, str) or len(draft) > MAX_DRAFT_CHARS:
                raise ValueError(f"草稿请控制在 {MAX_DRAFT_CHARS} 字以内。")
            actual_draft = draft.strip()
            perturbation = "manual"
        else:
            actual_draft = self.make_draft(evidence_id, perturbation)
        trace.append({"stage": "草稿", "status": "done", "detail": "人工编辑草稿" if manual else "从 Top-1 证据生成抽取式草稿"})
        audit = self.audit(actual_draft, evidence_id)
        evidence_text = self.by_id[evidence_id].raw["text"]
        if audit["action"] == "repair":
            correction = evidence_text
            action_label = "高风险草稿已拦截，修正为检索原文"
            trace.append({"stage": "处置", "status": "repaired", "detail": "回退为 Top-1 证据原文"})
        else:
            correction = actual_draft
            action_label = "未发现规则风险，保留当前草稿"
            trace.append({"stage": "处置", "status": "accepted", "detail": "输出仍为草稿/摘录，不是事实认证"})
        trace.insert(1, {"stage": "检索", "status": "done", "detail": f"返回 {len(retrieval)} 个候选；Top-1 支持文档 {evidence_id}"})
        return {
            "question": question,
            "retrieval": {"accepted": True, "threshold": self.threshold, "top_score": top["score"], "results": retrieval},
            "draft": actual_draft,
            "audit": audit,
            "correction": correction,
            "correction_label": action_label,
            "trace": trace,
            "provenance": {"generator": "extractive-only", "llm_called": False, "draft_mode": "manual" if manual else perturbation, "evidence_id": evidence_id},
        }
