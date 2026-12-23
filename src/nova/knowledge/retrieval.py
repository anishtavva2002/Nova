"""Bounded context retrieval for Nova's unified memory graph."""
from nova.knowledge.repository import KnowledgeGraph


class MemoryRetriever:
    """Build compact context from indexed fact search and bounded graph traversal."""

    def __init__(self, graph: KnowledgeGraph, *, max_depth: int = 2,
                 max_candidates: int = 100) -> None:
        self.graph = graph
        self.max_depth = max(1, min(int(max_depth), 3))
        self.max_candidates = max(1, min(int(max_candidates), 100))

    def retrieve(self, query: str, *, max_items: int = 20,
                 include_sensitive: bool = False,
                 include_untrusted: bool = False) -> dict:
        max_items = max(1, min(int(max_items), 50))
        query_limit = min(self.max_candidates, max_items + 1)
        facts = self.graph.search_facts(
            query, limit=query_limit,
            include_sensitive=include_sensitive,
            include_untrusted=include_untrusted,
        )
        relationships = []
        seen_subjects = set()
        for fact in facts:
            if fact.subject_id in seen_subjects:
                continue
            seen_subjects.add(fact.subject_id)
            remaining = max_items - len(relationships)
            if remaining <= 0:
                break
            relationships.extend(self.graph.related(
                fact.subject_id, depth=self.max_depth, limit=remaining,
                include_sensitive=include_sensitive,
                include_untrusted=include_untrusted,
            ))
        return {
            "query": query,
            "facts": facts[:max_items],
            "relationships": relationships[:max_items],
            "truncated": len(facts) > max_items or (
                len(facts) == self.max_candidates and self.max_candidates <= max_items
            ),
        }
