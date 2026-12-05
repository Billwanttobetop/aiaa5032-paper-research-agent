"""D adapters around the released B index; no teammate algorithms are changed."""
import json
from pathlib import Path
from module_b.retriever import RankedEvidenceSearch
from module_b.variants import Variants
from module_c.model import ModelClient, ModelError
from paper_agent.tracing import trace_step, PipelineError


class QueryClient(ModelClient):
    def complete(self, system, payload):
        try:
            with trace_step([], "LLM.prepare_query", model=self.model,
                            purpose="将问题转为英文检索词，不生成论文答案") as event:
                result = super().complete(system, payload)
                event["outputs"] = {"model": self.model, "latest_line": result.get("query", "")[:180],
                                    "usage": {k: self.calls[-1].get(k) for k in
                                              ("prompt_tokens", "completion_tokens", "cost_rmb")}}
                return result
        except PipelineError as exc:
            if isinstance(exc.__cause__,ModelError): raise exc.__cause__
            raise


class ProjectSearch:
    def __init__(self, base, store, llm, data_dir):
        self.base, self.store, self.llm = base, store, llm
        self.data_dir = Path(data_dir)
        self.live = False  # Explicit server startup enables network model calls.
        self.cache = {}
        self.variants = None

    def enable_live(self):
        self.live = True
        self.variants = None
        self.cache.clear()

    def _variants(self):
        if self.variants is None:
            client = None
            if self.live and self.llm.available:
                client = QueryClient(self.llm.base_url, self.llm.model, self.llm.api_key,
                                     max_tokens=200, timeout=15)
            self.variants = Variants(self.data_dir / "b_query_cache.sqlite", client,
                                     batch="ui-query-v1-" + self.llm.model)
        return self.variants

    def search_evidence(self, question, paper_ids, top_k=5):
        # A single public B implementation handles both Full10 and user folders.
        versions = tuple((p, self.store.get_paper(p).card["source_version"])
                         for p in sorted(paper_ids))
        if versions not in self.cache:
            self.cache[versions] = RankedEvidenceSearch(self.store, sorted(paper_ids),
                                                       method="SourceAware", variants=self._variants())
            if len(self.cache) > 8:
                self.cache.pop(next(iter(self.cache)))
        return self.cache[versions].search_evidence(question, paper_ids, top_k)
