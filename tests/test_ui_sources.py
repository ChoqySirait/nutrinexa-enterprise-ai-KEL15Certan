"""Unit tests untuk presenter sitasi grounding (`src/ui/presenters/sources.py`)."""

from __future__ import annotations

from src.ui.contracts import AuditView, RunViewState, SourceCard
from src.ui.presenters.sources import (
    CSS,
    linkify_citations,
    render_audit_badge,
    render_sources_panel,
)
from src.ui.texts import AUDIT_LABELS, EMPTY_STATES


def test_linkify_citations_html_and_plain_modes() -> None:
    cited = [
        SourceCard(
            index=1,
            source_id="SOP-INVENTORY-FEFO-2026",
            chunk_id="SOP-INVENTORY-FEFO-2026_p001_c0000",
            title="SOP Rotasi Inventaris FEFO",
            similarity=0.891,
            decision="accept",
        )
    ]
    answer = (
        "Gunakan prinsip FEFO [SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000 | Bag: 1]. "
        "Tag tak dikenal [SOP-X | unknown_chunk] dibiarkan."
    )

    html_out = linkify_citations(answer, cited, as_html=True)
    assert "href='#nx-src-1'" in html_out
    assert "class='nx-cite'" in html_out
    assert ">[1]</a>" in html_out
    assert "(89%)" in html_out
    assert "[SOP-X | unknown_chunk]" in html_out

    plain_out = linkify_citations(answer, cited, as_html=False)
    assert "<a " not in plain_out
    assert "FEFO [1]." in plain_out
    assert "[SOP-X | unknown_chunk]" in plain_out

    assert linkify_citations("", cited) == ""


def test_render_audit_badge_variants_and_repair_semantics() -> None:
    assert render_audit_badge(None) == ""
    assert render_audit_badge(RunViewState(query="halo")) == ""

    verified_state = RunViewState(
        query="q",
        audit=AuditView(
            grounding_verified=True,
            verified_citations_count=2,
            claims_fully_supported=True,
            citation_repair=True,
        ),
    )
    verified_html = render_audit_badge(verified_state)
    assert "nx-audit-ok" in verified_html
    assert AUDIT_LABELS[True] in verified_html
    assert AUDIT_LABELS["repaired"] in verified_html

    weak_state = RunViewState(
        query="q",
        audit=AuditView(
            grounding_verified=True,
            verified_citations_count=1,
            claim_support_checked=1,
            claims_fully_supported=False,
            weak_claims=[
                {
                    "sentence": "Disimpan di freezer -18 C selama 6 bulan.",
                    "support_ratio": 0.1,
                    "source_id": "SOP-INVENTORY-FEFO-2026",
                }
            ],
        ),
    )
    weak_html = render_audit_badge(weak_state)
    assert "nx-audit-warn" in weak_html
    assert "Sumber valid, 1 kalimat perlu dicek" in weak_html
    assert "Disimpan di freezer -18 C selama 6 bulan." in weak_html

    warn_state = RunViewState(
        query="q",
        audit=AuditView(
            grounding_verified=False,
            unverified_refs=["FAKE-ID"],
            unsupported_numbers=["999"],
        ),
    )
    warn_html = render_audit_badge(warn_state)
    assert "nx-audit-err" in warn_html
    assert "Perlu dicek:" in warn_html
    assert "1 sitasi tidak ditemukan" in warn_html
    assert "1 angka belum cocok" in warn_html

    ops_state = RunViewState(
        query="q",
        answer_replaced_reason="enforced_refusal",
        audit=AuditView(grounding_verified=None, tool_references=["expiry_warning_days"]),
    )
    ops_html = render_audit_badge(ops_state)
    assert "nx-audit-neutral" in ops_html
    assert AUDIT_LABELS[None] in ops_html
    assert AUDIT_LABELS["repaired"] in ops_html


def test_render_sources_panel_renders_zones_snippets_and_mcp_policies() -> None:
    assert EMPTY_STATES["sources"] in render_sources_panel(None)
    assert EMPTY_STATES["sources"] in render_sources_panel(RunViewState(query="q"))

    state = RunViewState(
        query="q",
        cited=[
            SourceCard(
                index=1,
                source_id="SOP-INVENTORY-FEFO-2026",
                chunk_id="SOP-INVENTORY-FEFO-2026_p001_c0000",
                title="SOP Rotasi Inventaris FEFO",
                document_type="team_authored_sop",
                page_start=2,
                category="sop",
                similarity=0.8912,
                decision="accept",
                text_snippet="Bahan dengan masa simpan terdekat keluar lebih dahulu.",
            )
        ],
        retrieved_only=[
            SourceCard(
                index=1,
                source_id="PEDOMAN-GIZI-2014",
                chunk_id="PEDOMAN-GIZI-2014_p002_c0001",
                title="Pedoman Gizi Seimbang",
                document_type="official_regulation",
                category="pedoman",
                similarity=0.848,
                decision="abstain",
                text_snippet="Suhu penyimpanan perlu dikendalikan.",
            )
        ],
        tool_references=[
            {
                "policy_key": "expiry_warning_days",
                "value": 3,
                "unit": "hari",
                "description": "Batas peringatan bahan mendekati kedaluwarsa.",
                "source_ref": "SOP-INVENTORY-FEFO-2026 §1",
            }
        ],
        audit=AuditView(
            grounding_verified=True,
            verified_citations_count=1,
            tool_references=["expiry_warning_days"],
        ),
    )

    panel = render_sources_panel(state)
    assert "1 sumber dikutip · 2 diambil" in panel
    assert "Sumber dikutip" in panel
    assert "id='nx-src-1'" in panel
    assert "Kecocokan 89%" in panel
    assert "width: 89.1%;" in panel
    assert "SOP simulasi tim · halaman 2" in panel
    assert "Lihat kutipan" in panel
    assert "Detail teknis" in panel
    assert "0,891" in panel
    assert "Bahan dengan masa simpan terdekat keluar lebih dahulu." in panel
    # Panel sumber tidak mengulang lencana audit yang sama
    assert "nx-audit-ok" not in panel

    # Pastikan urutan kartu disitasi selalu mengikuti card.index
    unordered = RunViewState(
        query="q",
        cited=[
            SourceCard(index=2, source_id="S2", chunk_id="S2_c1", title="Sumber Kedua", decision="accept"),
            SourceCard(index=1, source_id="S1", chunk_id="S1_c1", title="Sumber Pertama", decision="accept"),
        ],
    )
    unordered_html = render_sources_panel(unordered)
    assert unordered_html.index("id='nx-src-1'") < unordered_html.index("id='nx-src-2'")

    assert "Diambil tetapi tidak dikutip (1)" in panel
    assert "Regulasi resmi" in panel
    assert "Kecocokan 85%" in panel
    assert "Kecocokan di batas ambang, dijawab hati-hati" in panel

    assert "Kebijakan operasional" in panel
    assert "kebijakan simulasi tim" in panel
    assert "3 hari" in panel
    assert "Batas peringatan bahan mendekati kedaluwarsa." in panel
    assert "SOP-INVENTORY-FEFO-2026 §1" in panel
    assert ".nx-src-card:target" in CSS


def test_sources_presenter_escapes_xss_payloads() -> None:
    xss_title = "<script>alert('xss')</script>"
    xss_attr = "' onclick='alert(1)"
    state = RunViewState(
        query="q",
        cited=[
            SourceCard(
                index=1,
                source_id="SOP-1",
                chunk_id="SOP-1_p001_c0000",
                title=f"{xss_title}{xss_attr}",
                category="<img src=x onerror=alert(1)>",
                similarity=0.9,
                decision="<svg onload=alert(1)>",
                text_snippet="<script>document.cookie</script>",
            )
        ],
        tool_references=[
            {
                "policy_key": "<script>k</script>",
                "value": "<b>10</b>",
                "unit": "<i>kg</i>",
                "description": "<img src=x onerror=alert(2)>",
                "source_ref": "<script>ref</script>",
            }
        ],
        audit=AuditView(
            grounding_verified=False,
            unverified_refs=["<script>bad_ref</script>"],
            unsupported_numbers=["<img onerror=alert(3)>"],
        ),
    )

    link = linkify_citations("[SOP-1 | SOP-1_p001_c0000]", state.cited, as_html=True)
    assert "<script>" not in link
    assert "&#x27; onclick=&#x27;" in link

    badge = render_audit_badge(state)
    assert "<script>" not in badge

    panel = render_sources_panel(state)
    assert "<script>" not in panel
    assert "<img " not in panel
    assert "<svg " not in panel
    assert "&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;" in panel
    assert "&lt;svg onload=alert(1)&gt;" in panel
    assert "&lt;script&gt;bad_ref&lt;/script&gt;" in panel
