import asyncio

from scva.models.paper import Claim, ClaimSupportLabel, PaperKnowledge
from scva.oracle import AIOracle, AIResponse, AsyncOracle, NullOracle
from scva.stages import run_stage_07, run_stage_07_async

ABSTRACT = "We study unrelated quantum chromodynamics lattice gauge simulations."
CLAIMS = [Claim(claim_id=f"c{i}", text="Transformers outperform recurrent networks in translation", citation_keys=[f"k{i}"]) for i in range(6)]
KMAP = {f"k{i}": PaperKnowledge(key=f"k{i}", title="T", abstract=ABSTRACT) for i in range(6)}


class Scripted(AsyncOracle):
    provider_name = "scripted"
    max_concurrency = 2

    def __init__(self, label="DOES_NOT_SUPPORT"):
        self.label, self.active, self.peak, self.calls = label, 0, 0, 0

    async def _complete(self, session, prompt):
        self.calls += 1
        self.active += 1
        self.peak = max(self.peak, self.active)
        await asyncio.sleep(0.05)
        self.active -= 1
        return '{"result": {"label": "%s", "explanation": "e"}, "confidence": 0.9}' % self.label


def test_async_stage_overrides_rule_based_and_respects_concurrency_limit():
    o = Scripted(label="does not support")  # odd casing is tolerated
    results = asyncio.run(run_stage_07_async(CLAIMS, KMAP, o))
    assert len(results) == 6 and o.calls == 6
    assert {r.label for r in results} == {ClaimSupportLabel.DOES_NOT_SUPPORT}
    assert results[0].verified_by == "scripted"
    assert o.peak == 2


def test_unusable_answer_keeps_rule_based_verdict():
    base = asyncio.run(run_stage_07_async(CLAIMS, KMAP, NullOracle()))
    o = Scripted(label="MAYBE")
    got = asyncio.run(run_stage_07_async(CLAIMS, KMAP, o))
    assert [r.label for r in got] == [r.label for r in base]
    assert all(r.verified_by == "rule_based" for r in got)


def test_sync_entry_point_handles_async_oracles():
    results = run_stage_07(CLAIMS[:2], KMAP, Scripted("CONTRADICTS"))
    assert [r.label for r in results] == [ClaimSupportLabel.CONTRADICTS] * 2


def test_sync_oracle_is_asked_one_by_one():
    class Sync(AIOracle):
        def query(self, q):
            return AIResponse(q.query_id, {"label": "INDIRECT_SUPPORT"}, 0.8, "", "sync")

    results = asyncio.run(run_stage_07_async(CLAIMS[:3], KMAP, Sync()))
    assert {r.label for r in results} == {ClaimSupportLabel.INDIRECT_SUPPORT}


def test_missing_paper_text_is_unverified_without_asking_the_oracle():
    o = Scripted()
    results = asyncio.run(run_stage_07_async(CLAIMS[:1], {}, o))
    assert results[0].label is ClaimSupportLabel.UNVERIFIED and o.calls == 0
