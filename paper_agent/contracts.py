"""The shared Python interface between Modules A, B, C and D (contract v1)."""

from dataclasses import dataclass
from typing import Protocol

Question = str | dict


@dataclass
class PaperBundle:
    card: dict
    rows: list[dict]
    evidence_ids: list[str]


@dataclass
class SearchResult:
    evidence: list[dict]
    no_evidence: list[str]
    excluded_by_budget: list[str]
    strategy: str = ""


class PaperStore(Protocol):
    def get_paper(self, paper_id: str) -> PaperBundle: ...
    def get_evidence(self, evidence_id: str) -> dict: ...
    def get_figure(self, evidence_id: str) -> dict: ...


class EvidenceSearch(Protocol):
    def search_evidence(self, question: str, paper_ids: list[str], top_k: int = 5) -> SearchResult: ...


class ComparePapers(Protocol):
    def __call__(self, question: Question, cards: list[dict], evidence: list[dict], rows: list[dict]) -> dict: ...


class Controller(Protocol):
    def answer_question(self, question: Question, paper_ids: list[str]) -> dict: ...
