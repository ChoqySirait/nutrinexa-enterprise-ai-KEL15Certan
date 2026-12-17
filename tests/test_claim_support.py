"""Unit tests untuk verifikasi dukungan klaim non-numerik di `HallucinationGuard`."""

from __future__ import annotations

from src.agent_core import AgentRunResult, ThoughtStep
from src.agent_service import _build_grounding_audit_dict
from src.rag_knowledge_tool import CLAIM_SUPPORT_THRESHOLD, HallucinationGuard
from src.ui.contracts import RunViewState
from src.ui.reducer import finalize_run


def _fefo_steps() -> list[ThoughtStep]:
    return [
        ThoughtStep(
            step_number=1,
            thought="Cari aturan FEFO.",
            action_name="retrieve_knowledge_base",
            action_input={"query": "aturan FEFO"},
            action_source="rag",
            observation={
                "status": "ok",
                "decision": "accept",
                "results": [
                    {
                        "source_id": "SOP-INVENTORY-FEFO-2026",
                        "chunk_id": "SOP-INVENTORY-FEFO-2026_p001_c0000",
                        "source_title": "SOP Rotasi Inventaris FEFO",
                        "text": (
                            "Prinsip FEFO (First Expired, First Out) mewajibkan bahan dengan "
                            "tanggal kedaluwarsa terdekat dikeluarkan lebih dahulu dari gudang."
                        ),
                    },
                    {
                        "source_id": "SOP-STORAGE-COLD-2026",
                        "chunk_id": "SOP-STORAGE-COLD-2026_p001_c0001",
                        "source_title": "SOP Penyimpanan Dingin",
                        "text": "Daging segar disimpan pada ruang pendingin bersuhu nol sampai empat derajat.",
                    },
                ],
            },
        )
    ]


def test_faithful_paraphrase_is_supported() -> None:
    guard = HallucinationGuard()
    answer = (
        "Menurut aturan FEFO, bahan yang tanggal kedaluwarsanya paling dekat "
        "dikeluarkan lebih dahulu dari gudang "
        "[SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000]."
    )
    out = guard.post_answer_hook(answer, _fefo_steps())

    assert "Peringatan Verifikasi" not in out
    assert guard.last_audit is not None
    assert guard.last_audit.grounding_verified is True
    assert guard.last_audit.claim_support_checked == 1
    assert guard.last_audit.weak_claims == []
    assert guard.last_audit.claims_fully_supported is True


def test_unsupported_non_numeric_claim_is_flagged_as_weak_without_breaking_m4_verified() -> None:
    guard = HallucinationGuard()
    answer = (
        "Bahan wajib disimpan di freezer -18 °C selama 6 bulan penuh "
        "[SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000]."
    )
    # Disable numeric check so we isolate the non-numeric claim-support audit
    guard.verify_numeric_claims = False
    guard.post_answer_hook(answer, _fefo_steps())

    assert guard.last_audit is not None
    # Kebijakan M4: grounding_verified tidak diubah oleh weak_claims
    assert guard.last_audit.grounding_verified is True
    assert guard.last_audit.claim_support_checked == 1
    assert guard.last_audit.claims_fully_supported is False
    assert len(guard.last_audit.weak_claims) == 1
    weak = guard.last_audit.weak_claims[0]
    assert weak["source_id"] == "SOP-INVENTORY-FEFO-2026"
    assert weak["support_ratio"] < CLAIM_SUPPORT_THRESHOLD
    assert len(weak["sentence"]) <= 200


def test_short_sentences_are_skipped_and_multi_citation_uses_union_of_chunks() -> None:
    guard = HallucinationGuard()
    answer = (
        "Gunakan FEFO [SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000]. "
        "Bahan tanggal kedaluwarsa terdekat dikeluarkan dahulu dan daging segar disimpan di ruang pendingin "
        "[SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000] "
        "[SOP-STORAGE-COLD-2026 | SOP-STORAGE-COLD-2026_p001_c0001]."
    )
    guard.post_answer_hook(answer, _fefo_steps())

    assert guard.last_audit is not None
    # Kalimat pertama ("Gunakan FEFO") < 3 kata isi -> dilewati; hanya kalimat kedua yang dicek
    assert guard.last_audit.claim_support_checked == 1
    assert guard.last_audit.claims_fully_supported is True
    assert guard.last_audit.weak_claims == []


def test_audit_view_and_reducer_populate_claim_support_fields() -> None:
    guard = HallucinationGuard()
    guard.verify_numeric_claims = False
    steps = _fefo_steps()
    answer = (
        "Semua karung beras dicuci dengan disinfektan industri setiap pagi "
        "[SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000]."
    )
    guard.post_answer_hook(answer, steps)
    assert guard.last_audit is not None

    run_res = AgentRunResult(
        query="q",
        answer=answer,
        steps=steps,
        terminated_reason="final_answer",
    )
    audit_dict = _build_grounding_audit_dict(run_res, guard.last_audit)
    run_res.metadata["grounding_audit"] = audit_dict

    state = RunViewState(query="q")
    finalize_run(state, run_res)
    assert state.audit is not None
    assert state.audit.claim_support_checked == 1
    assert state.audit.claims_fully_supported is False
    assert len(state.audit.weak_claims) == 1
