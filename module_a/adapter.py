"""Select the teammate's bundled evidence SDK or an explicit saved-record fixture."""

from paper_agent.contracts import PaperStore
from paper_agent.module_a import FixturePaperStore


def build_store(corpus: dict) -> PaperStore:
    provider = corpus.get("provider")
    if provider == "module_a_full10":
        from .full10 import Full10PaperStore
        return Full10PaperStore()
    if provider is not None:
        raise ValueError(f"Unknown Module A provider: {provider!r}")
    return FixturePaperStore(corpus)
