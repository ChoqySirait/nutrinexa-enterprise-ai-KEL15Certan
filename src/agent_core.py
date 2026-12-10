"""
NutriNexa ReAct Agent Core & Gemini 2.5 Flash Orchestration (Milestone T04 — Bagian 2).

Mengimplementasikan siklus penalaran otonom Thought -> Action -> Observation
menggunakan SDK resmi `google-genai` (model `gemini-2.5-flash`) yang terhubung
ke server alat operasional FastMCP melalui `fastmcp.Client`, serta menyediakan
titik ekstensi modular untuk RAG Knowledge Tool (Bagian 3) dan Thought Trace
Logger / Integration CLI (Bagian 4).
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from fastmcp import Client
from google import genai
from google.genai import types

logger = logging.getLogger(__name__)

DEFAULT_MODEL_NAME = "gemini-2.5-flash"
DEFAULT_FALLBACK_MODELS: tuple[str, ...] = ("gemini-3.5-flash-lite", "gemini-3.5-flash")

DEFAULT_REACT_SYSTEM_INSTRUCTION = """Anda adalah Agen Cerdas Enterprise NutriNexa (Enterprise Food Waste, Nutrition & Catering Optimizer).

Anda WAJIB mengikuti siklus penalaran ReAct (Thought -> Action -> Observation) secara disiplin sebelum menjawab pengguna:
1. THOUGHT: Rencanakan langkah secara ringkas dan logis. Tentukan apakah pertanyaan membutuhkan pencarian dokumen pengetahuan internal (jika tersedia alat pengetahuan/RAG), pemanggilan alat operasional MCP (cek stok, katalog pangan, diskon, status transaksi, substitusi bahan A*, optimasi menu CSP), atau kombinasi keduanya secara bertahap.
2. ACTION: Panggil alat yang paling tepat dengan argumen JSON yang valid sesuai skema. JANGAN pernah mengarang angka stok, status transaksi, hasil diskon, jalur substitusi, daftar resep, atau isi regulasi tanpa mengamati hasil alat terlebih dahulu.
3. OBSERVATION & SELF-CORRECTION: Periksa setiap hasil alat dengan cermat.
   - Jika alat mengembalikan `"status": "error"` (misalnya `INVENTORY_ITEM_NOT_FOUND`, `TRANSACTION_NOT_FOUND`, `INVALID_ARGUMENTS`, `NO_FEASIBLE_MENU`, atau `INVALID_INGREDIENT_OR_NODE`), baca `error_code`, `message`, serta `details` (seperti `available_items`, `available_transaction_ids`, atau `supported_catalog_items`).
   - Perbaiki argumen atau pilih strategi alternatif (misalnya mengecek `list_food_catalog` atau mencari substitusi via `find_ingredient_substitution` ketika stok habis), lalu coba lagi tanpa mengulang panggilan gagal yang identik.
4. GROUNDED SYNTHESIS: Susun jawaban akhir dalam bahasa Indonesia yang jelas, terstruktur, dan 100% berlandaskan hasil observasi alat. Jika data tidak ditemukan atau di luar cakupan alat/korpus, sampaikan keterbatasan tersebut secara jujur tanpa berspekulasi."""


class AgentError(Exception):
    """Base exception untuk modul orkestrasi agen ReAct NutriNexa."""


class AgentConfigurationError(AgentError, ValueError):
    """Dilemparkan ketika konfigurasi agen, API key, atau definisi tool tidak valid."""


class AgentExecutionError(AgentError):
    """Dilemparkan ketika terjadi kegagalan fatal pada orkestrasi agen."""


@dataclass(frozen=True)
class LocalToolSpec:
    """
    Kontrak pendaftaran tool lokal (misalnya RAG Knowledge Tool dari Bagian 3)
    agar dapat dijalankan bersama tool MCP oleh agen ReAct.
    """

    name: str
    description: str
    parameters_json_schema: dict[str, Any]
    handler: Callable[..., dict[str, Any] | Awaitable[dict[str, Any]]]
    source: str = "local"

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise AgentConfigurationError("Nama LocalToolSpec wajib berupa string non-kosong.")
        if not isinstance(self.parameters_json_schema, dict):
            raise AgentConfigurationError(f"Skema parameter tool '{self.name}' wajib berupa dictionary JSON Schema.")
        if not callable(self.handler):
            raise AgentConfigurationError(f"Handler untuk tool '{self.name}' wajib callable.")

    def to_function_declaration(self) -> types.FunctionDeclaration:
        schema = dict(self.parameters_json_schema)
        schema.setdefault("type", "object")
        schema.setdefault("properties", {})
        return types.FunctionDeclaration(
            name=self.name,
            description=self.description,
            parameters_json_schema=schema,
        )


@dataclass
class ThoughtStep:
    """Rekaman satu siklus Thought -> Action -> Observation dalam loop ReAct."""

    step_number: int
    thought: str
    action_name: str | None = None
    action_input: dict[str, Any] | None = None
    action_source: str | None = None
    observation: dict[str, Any] | None = None
    is_error: bool = False
    is_self_correction: bool = False
    latency_ms: float = 0.0
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_number": self.step_number,
            "thought": self.thought,
            "action_name": self.action_name,
            "action_input": self.action_input,
            "action_source": self.action_source,
            "observation": self.observation,
            "is_error": self.is_error,
            "is_self_correction": self.is_self_correction,
            "latency_ms": round(self.latency_ms, 2),
            "timestamp": self.timestamp,
        }


@dataclass
class AgentRunResult:
    """Hasil akhir eksekusi agen ReAct beserta seluruh jejak penalaran (thought trace)."""

    query: str
    answer: str
    steps: list[ThoughtStep] = field(default_factory=list)
    available_tools: list[str] = field(default_factory=list)
    tool_calls_count: int = 0
    self_corrections_count: int = 0
    terminated_reason: Literal["final_answer", "max_steps_reached", "loop_detected", "model_error"] = "final_answer"
    model_name: str = DEFAULT_MODEL_NAME
    total_latency_ms: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)
    conversation_history: list[Any] = field(default_factory=list, repr=False)

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "query": self.query,
            "answer": self.answer,
            "terminated_reason": self.terminated_reason,
            "model_name": self.model_name,
            "tool_calls_count": self.tool_calls_count,
            "self_corrections_count": self.self_corrections_count,
            "total_latency_ms": round(self.total_latency_ms, 2),
            "available_tools": list(self.available_tools),
            "steps": [step.to_dict() for step in self.steps],
        }
        if self.metadata:
            payload["metadata"] = dict(self.metadata)
        return payload

    def format_thought_trace(self) -> str:
        """Memformat jejak penalaran Thought -> Action -> Observation menjadi teks terstruktur."""
        lines: list[str] = [f"Query: {self.query}", f"Model: {self.model_name}", ""]
        for step in self.steps:
            correction_tag = " [SELF-CORRECTION]" if step.is_self_correction else ""
            lines.append(f"--- Step {step.step_number}{correction_tag} ({step.latency_ms:.1f} ms) ---")
            lines.append(f"Thought: {step.thought or '(tidak ada teks penalaran eksplisit)'}")
            if step.action_name:
                lines.append(
                    f"Action ({step.action_source or 'tool'}): {step.action_name}"
                    f"({json.dumps(step.action_input or {}, ensure_ascii=False)})"
                )
                obs_preview = json.dumps(step.observation, ensure_ascii=False)
                lines.append(f"Observation [{'ERROR' if step.is_error else 'OK'}]: {obs_preview}")
            else:
                lines.append("Action: FINAL_ANSWER")
            lines.append("")
        lines.append(f"Final Answer ({self.terminated_reason}):\n{self.answer}")
        return "\n".join(lines)


def _resolve_default_mcp_target() -> Any:
    """Mengimpor instance FastMCP default secara lazy untuk menghindari circular import."""
    from src.mcp_server import mcp as default_mcp_server

    return default_mcp_server


def _mcp_tool_to_declaration(tool: Any) -> types.FunctionDeclaration:
    """Mengonversi definisi tool FastMCP menjadi FunctionDeclaration SDK google-genai."""
    # FastMCP v2+ memakai `input_schema`; fallback ke `inputSchema` untuk kompatibilitas versi lama
    raw_schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None)
    schema = dict(raw_schema) if isinstance(raw_schema, dict) else {"type": "object", "properties": {}}
    schema.setdefault("type", "object")
    schema.setdefault("properties", {})
    return types.FunctionDeclaration(
        name=str(tool.name),
        description=str(getattr(tool, "description", "") or ""),
        parameters_json_schema=schema,
    )


def _parse_mcp_call_result(tool_name: str, result: Any) -> tuple[dict[str, Any], bool]:
    """Menormalisasi CallToolResult FastMCP menjadi pasangan (observation_dict, is_error)."""
    protocol_error = bool(getattr(result, "is_error", False))
    payload: dict[str, Any] | None = None

    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        payload = dict(structured)
    else:
        data = getattr(result, "data", None)
        if isinstance(data, dict):
            payload = dict(data)
        elif isinstance(data, str):
            payload = _try_parse_json_object(data)

    if payload is None:
        text_chunks = [
            str(getattr(block, "text", block))
            for block in (getattr(result, "content", None) or [])
            if getattr(block, "text", None) is not None or isinstance(block, str)
        ]
        joined_text = "\n".join(text_chunks).strip()
        parsed = _try_parse_json_object(joined_text) if joined_text else None
        if parsed is not None:
            payload = parsed
        elif protocol_error:
            payload = {
                "status": "error",
                "tool": tool_name,
                "error_code": "MCP_PROTOCOL_ERROR",
                "message": joined_text or f"Pemanggilan tool MCP '{tool_name}' gagal.",
            }
        else:
            payload = {
                "status": "ok",
                "tool": tool_name,
                "data": {"raw_text": joined_text},
            }

    if protocol_error and payload.get("status") != "error":
        payload["status"] = "error"
        payload.setdefault("tool", tool_name)
        payload.setdefault("error_code", "MCP_PROTOCOL_ERROR")

    is_error = protocol_error or payload.get("status") == "error"
    return payload, is_error


def _try_parse_json_object(raw_text: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(raw_text)
    except (json.JSONDecodeError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _attach_self_correction_hint(observation: dict[str, Any]) -> dict[str, Any]:
    """Menambahkan petunjuk koreksi diri terstruktur pada observasi error bila belum tersedia."""
    enriched = dict(observation)
    if enriched.get("status") != "error" or "self_correction_hint" in enriched:
        return enriched

    error_code = str(enriched.get("error_code", ""))
    hints = {
        "INVENTORY_ITEM_NOT_FOUND": (
            "Periksa daftar `details.available_items` dan panggil ulang dengan nama bahan yang persis sesuai."
        ),
        "TRANSACTION_NOT_FOUND": (
            "Periksa daftar `details.available_transaction_ids` dan pastikan ID transaksi yang diminta valid."
        ),
        "INVALID_INGREDIENT_OR_NODE": (
            "Periksa `details.supported_catalog_items` atau panggil `list_food_catalog` untuk melihat nama bahan valid."
        ),
        "NO_FEASIBLE_MENU": (
            "Longgarkan rentang kalori (`cal_min`/`cal_max`), periksa slot makan, atau setel `prioritize_expiring=False` jika konflik dengan alergen."
        ),
        "INVALID_ARGUMENTS": (
            "Perbaiki tipe data atau nilai argumen sesuai pesan validasi pada `details.errors` atau skema tool."
        ),
        "MCP_PROTOCOL_ERROR": (
            "Periksa nama tool dan tipe argumen JSON sesuai skema sebelum memanggil ulang."
        ),
    }
    enriched["self_correction_hint"] = hints.get(
        error_code,
        "Evaluasi penyebab error pada `message` dan `details`, lalu ubah argumen atau pilih tool alternatif.",
    )
    return enriched


def _canonical_call_signature(tool_name: str, args: dict[str, Any]) -> str:
    return f"{tool_name}:{json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)}"


class NutriNexaReActAgent:
    """
    Orkestrator Agen ReAct berbasis Google Gemini 2.5 Flash dan FastMCP Client.

    Menjalankan siklus otonom Thought -> Action -> Observation dengan dukungan:
    - Penemuan skema tool dan eksekusi protokol MCP via `fastmcp.Client`
    - Pendaftaran tool lokal tambahan (`extra_tools`, misalnya RAG Knowledge Tool)
    - Koreksi diri mandiri (self-correction) ketika tool mengembalikan error
    - Penjaga loop (loop guard) dan batas iterasi maksimum
    - Callback & hook untuk pencatatan Thought Trace dan verifikasi jawaban
    """

    def __init__(
        self,
        mcp_target: Any = None,
        *,
        model_name: str = DEFAULT_MODEL_NAME,
        fallback_models: Sequence[str] = DEFAULT_FALLBACK_MODELS,
        api_key: str | None = None,
        genai_client: Any | None = None,
        extra_tools: Sequence[LocalToolSpec] | None = None,
        system_instruction: str | None = None,
        extra_instructions: str | None = None,
        max_steps: int = 8,
        max_duplicate_calls: int = 2,
        model_retry_attempts: int = 2,
        temperature: float = 0.2,
        include_thoughts: bool = True,
        thinking_budget: int | None = 1024,
        on_step: Callable[[ThoughtStep], None] | None = None,
        post_observation_hook: Callable[[str, dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None,
        post_answer_hook: Callable[[str, list[ThoughtStep]], str] | None = None,
    ) -> None:
        if max_steps < 1:
            raise AgentConfigurationError("`max_steps` minimal bernilai 1.")
        if max_duplicate_calls < 1:
            raise AgentConfigurationError("`max_duplicate_calls` minimal bernilai 1.")
        if model_retry_attempts < 1:
            raise AgentConfigurationError("`model_retry_attempts` minimal bernilai 1.")

        self.mcp_target = mcp_target if mcp_target is not None else _resolve_default_mcp_target()
        self.model_name = model_name
        self.fallback_models = tuple(m for m in fallback_models if m and m != model_name)
        self.api_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        self._genai_client = genai_client
        self.max_steps = max_steps
        self.max_duplicate_calls = max_duplicate_calls
        self.model_retry_attempts = model_retry_attempts
        self.temperature = temperature
        self.include_thoughts = include_thoughts
        self.thinking_budget = thinking_budget
        self.on_step = on_step
        self.post_observation_hook = post_observation_hook
        self.post_answer_hook = post_answer_hook

        base_instruction = system_instruction or DEFAULT_REACT_SYSTEM_INSTRUCTION
        if extra_instructions and extra_instructions.strip():
            self.system_instruction = f"{base_instruction.rstrip()}\n\n{extra_instructions.strip()}"
        else:
            self.system_instruction = base_instruction

        self._local_tools: dict[str, LocalToolSpec] = {}
        for spec in extra_tools or ():
            if spec.name in self._local_tools:
                raise AgentConfigurationError(f"Duplikasi nama tool lokal '{spec.name}'.")
            self._local_tools[spec.name] = spec

    @property
    def genai_client(self) -> Any:
        """Lazy initialization SDK `google.genai.Client` agar unit test tidak butuh API key saat konstruksi."""
        if self._genai_client is None:
            if not self.api_key:
                raise AgentConfigurationError(
                    "API key Gemini tidak ditemukan. Set environment variable `GEMINI_API_KEY` "
                    "atau kirim parameter `api_key` / `genai_client`."
                )
            self._genai_client = genai.Client(api_key=self.api_key)
        return self._genai_client

    def register_local_tool(self, spec: LocalToolSpec) -> None:
        """Mendaftarkan tool lokal tambahan (misal RAG tool dari Bagian 3) secara dinamis."""
        if spec.name in self._local_tools:
            raise AgentConfigurationError(f"Tool lokal '{spec.name}' sudah terdaftar.")
        self._local_tools[spec.name] = spec

    def _build_generate_config(
        self,
        declarations: list[types.FunctionDeclaration],
        *,
        disable_tools: bool = False,
    ) -> types.GenerateContentConfig:
        config_kwargs: dict[str, Any] = {
            "system_instruction": self.system_instruction,
            "temperature": self.temperature,
            "automatic_function_calling": types.AutomaticFunctionCallingConfig(disable=True),
        }
        if not disable_tools and declarations:
            config_kwargs["tools"] = [types.Tool(function_declarations=declarations)]

        if self.include_thoughts:
            thinking_kwargs: dict[str, Any] = {"include_thoughts": True}
            if self.thinking_budget is not None:
                thinking_kwargs["thinking_budget"] = self.thinking_budget
            config_kwargs["thinking_config"] = types.ThinkingConfig(**thinking_kwargs)
        elif self.thinking_budget is not None:
            config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=self.thinking_budget)

        return types.GenerateContentConfig(**config_kwargs)

    async def _discover_tools(
        self,
        mcp_client: Any,
    ) -> tuple[list[types.FunctionDeclaration], dict[str, str]]:
        """Menggabungkan deklarasi tool MCP dengan tool lokal tambahan."""
        mcp_tools = await mcp_client.list_tools()
        declarations: list[types.FunctionDeclaration] = []
        source_map: dict[str, str] = {}

        for tool in mcp_tools:
            name = str(tool.name)
            if name in self._local_tools:
                raise AgentConfigurationError(
                    f"Konflik nama tool '{name}' antara server MCP dan tool lokal terdaftar."
                )
            declarations.append(_mcp_tool_to_declaration(tool))
            source_map[name] = "mcp"

        for name, spec in self._local_tools.items():
            declarations.append(spec.to_function_declaration())
            source_map[name] = spec.source

        return declarations, source_map

    @staticmethod
    def _is_model_not_found_error(exc: Exception) -> bool:
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "").upper()
        msg = str(exc).upper()
        return code == 404 or status == "NOT_FOUND" or "404 NOT_FOUND" in msg

    @staticmethod
    def _is_transient_transport_error(exc: Exception) -> bool:
        code = getattr(exc, "code", None)
        if code in {429, 500, 502, 503, 504}:
            return True
        msg = str(exc).lower()
        return any(
            token in msg
            for token in (
                "disconnected without sending a response",
                "timed out",
                "timeout",
                "connection reset",
                "temporarily unavailable",
            )
        )

    async def _call_gemini(
        self,
        contents: list[Any],
        declarations: list[types.FunctionDeclaration],
        *,
        disable_tools: bool = False,
        active_model: str | None = None,
    ) -> tuple[Any, str]:
        config = self._build_generate_config(declarations, disable_tools=disable_tools)
        client = self.genai_client
        primary = active_model or self.model_name
        candidate_models = [primary, *(m for m in self.fallback_models if m != primary)]

        last_exc: Exception | None = None
        for idx, model_candidate in enumerate(candidate_models):
            for attempt in range(1, self.model_retry_attempts + 1):
                try:
                    response = await asyncio.to_thread(
                        client.models.generate_content,
                        model=model_candidate,
                        contents=contents,
                        config=config,
                    )
                    return response, model_candidate
                except Exception as exc:
                    last_exc = exc
                    has_next_model = idx + 1 < len(candidate_models)
                    if self._is_model_not_found_error(exc) and has_next_model:
                        logger.warning(
                            "Model '%s' tidak tersedia (404 NOT_FOUND); beralih ke model fallback '%s'.",
                            model_candidate,
                            candidate_models[idx + 1],
                        )
                        break
                    if self._is_transient_transport_error(exc) and attempt < self.model_retry_attempts:
                        await asyncio.sleep(0.5 * attempt)
                        continue
                    raise

        assert last_exc is not None
        raise last_exc

    @staticmethod
    def _extract_response_parts(response: Any) -> tuple[Any | None, str, list[Any], str]:
        """
        Memisahkan respons Gemini menjadi:
        (candidate_content, thought_text, function_calls, answer_text).
        """
        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            fallback_text = str(getattr(response, "text", "") or "").strip()
            return None, "", [], fallback_text

        content = getattr(candidates[0], "content", None)
        parts = getattr(content, "parts", None) or []

        thought_segments: list[str] = []
        answer_segments: list[str] = []
        function_calls: list[Any] = []

        for part in parts:
            fc = getattr(part, "function_call", None)
            if fc is not None:
                function_calls.append(fc)
                continue

            text = getattr(part, "text", None)
            if not text:
                continue

            if getattr(part, "thought", False):
                thought_segments.append(str(text).strip())
            else:
                answer_segments.append(str(text).strip())

        # Saat model memanggil fungsi sambil menulis teks penalaran non-thought,
        # anggap teks pra-aksi tersebut sebagai bagian dari Thought step.
        if function_calls and answer_segments:
            thought_segments.extend(answer_segments)
            answer_segments = []

        thought_text = "\n".join(seg for seg in thought_segments if seg).strip()
        answer_text = "\n".join(seg for seg in answer_segments if seg).strip()

        if not function_calls and not answer_text:
            raw_text = getattr(response, "text", None)
            if raw_text:
                answer_text = str(raw_text).strip()

        return content, thought_text, function_calls, answer_text

    async def _execute_tool(
        self,
        mcp_client: Any,
        tool_name: str,
        tool_args: dict[str, Any],
        source_map: dict[str, str],
    ) -> tuple[dict[str, Any], bool, str]:
        """Mengeksekusi tool (lokal atau MCP) dengan isolasi error yang aman."""
        source = source_map.get(tool_name, "mcp")

        try:
            if tool_name in self._local_tools:
                handler = self._local_tools[tool_name].handler
                raw_out = handler(**tool_args)
                if inspect.isawaitable(raw_out):
                    raw_out = await raw_out
                if isinstance(raw_out, dict):
                    observation = dict(raw_out)
                else:
                    observation = {"status": "ok", "tool": tool_name, "data": raw_out}
                is_error = observation.get("status") == "error"
            else:
                mcp_result = await mcp_client.call_tool(
                    tool_name,
                    tool_args,
                    raise_on_error=False,
                )
                observation, is_error = _parse_mcp_call_result(tool_name, mcp_result)
        except TypeError as exc:
            observation = {
                "status": "error",
                "tool": tool_name,
                "error_code": "INVALID_ARGUMENTS",
                "message": f"Argumen untuk tool '{tool_name}' tidak sesuai tanda tangan fungsi: {exc}",
            }
            is_error = True
        except Exception as exc:
            logger.exception("Kesalahan saat mengeksekusi tool '%s'", tool_name)
            observation = {
                "status": "error",
                "tool": tool_name,
                "error_code": "TOOL_EXECUTION_ERROR",
                "message": f"Eksekusi tool '{tool_name}' mengalami kegagalan: {exc}",
            }
            is_error = True

        if is_error:
            observation = _attach_self_correction_hint(observation)

        if self.post_observation_hook is not None:
            observation = self.post_observation_hook(tool_name, tool_args, observation)
            is_error = observation.get("status") == "error"

        return observation, is_error, source

    def _emit_step(self, step: ThoughtStep) -> None:
        if self.on_step is not None:
            self.on_step(step)

    async def _synthesize_on_limit(
        self,
        contents: list[Any],
        declarations: list[types.FunctionDeclaration],
        reason: Literal["max_steps_reached", "loop_detected"],
        active_model: str,
    ) -> str:
        """Meminta model menyintesis jawaban akhir ter-grounding ketika batas langkah atau loop tercapai."""
        notice = (
            "Batas langkah penalaran tercapai."
            if reason == "max_steps_reached"
            else "Pengulangan panggilan alat terdeteksi dan dihentikan."
        )
        synthesis_prompt = (
            f"[SISTEM: {notice} Jangan panggil alat lagi. Berikan jawaban akhir yang jujur "
            "berdasarkan seluruh observasi yang sudah dikumpulkan, dan jelaskan bagian mana "
            "yang belum dapat diselesaikan jika ada.]"
        )
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=synthesis_prompt)]))
        try:
            response, _ = await self._call_gemini(
                contents,
                declarations,
                disable_tools=True,
                active_model=active_model,
            )
            _, _, _, answer_text = self._extract_response_parts(response)
            if answer_text:
                contents.append(types.Content(role="model", parts=[types.Part.from_text(text=answer_text)]))
                return answer_text
        except Exception as exc:  # noqa: BLE001 - fallback aman saat sintesis penutup gagal
            logger.warning("Gagal menyintesis jawaban penutup saat %s: %s", reason, exc)

        fallback_text = (
            "Proses penalaran agen dihentikan sebelum penyelesaian penuh "
            f"({reason}). Silakan periksa ringkasan langkah observasi yang telah terekam."
        )
        contents.append(types.Content(role="model", parts=[types.Part.from_text(text=fallback_text)]))
        return fallback_text

    async def arun(
        self,
        query: str,
        conversation_history: list[Any] | None = None,
    ) -> AgentRunResult:
        """Menjalankan orkestrasi siklus ReAct secara asynchronous."""
        if not isinstance(query, str) or not query.strip():
            raise ValueError("Kueri pengguna tidak boleh kosong.")

        run_start = time.perf_counter()
        steps: list[ThoughtStep] = []
        tool_calls_count = 0
        self_corrections_count = 0
        seen_signatures: dict[str, int] = {}
        previous_step_had_error = False
        active_model = self.model_name

        contents: list[Any] = list(conversation_history or [])
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=query.strip())]))

        async with Client(self.mcp_target) as mcp_client:
            declarations, source_map = await self._discover_tools(mcp_client)
            available_tools = [decl.name for decl in declarations if decl.name]

            for step_idx in range(1, self.max_steps + 1):
                step_start = time.perf_counter()
                try:
                    response, active_model = await self._call_gemini(
                        contents,
                        declarations,
                        active_model=active_model,
                    )
                except Exception as exc:
                    logger.exception("Kegagalan pemanggilan Gemini API pada step %d", step_idx)
                    error_msg = f"Terjadi kegagalan saat menghubungi model LLM ({active_model}): {exc}"
                    err_step = ThoughtStep(
                        step_number=step_idx,
                        thought=f"Pemanggilan model gagal: {exc}",
                        is_error=True,
                        latency_ms=(time.perf_counter() - step_start) * 1000.0,
                    )
                    steps.append(err_step)
                    self._emit_step(err_step)
                    return AgentRunResult(
                        query=query,
                        answer=error_msg,
                        steps=steps,
                        available_tools=available_tools,
                        tool_calls_count=tool_calls_count,
                        self_corrections_count=self_corrections_count,
                        terminated_reason="model_error",
                        model_name=active_model,
                        total_latency_ms=(time.perf_counter() - run_start) * 1000.0,
                    )

                model_content, thought_text, function_calls, answer_text = self._extract_response_parts(response)

                if not function_calls:
                    final_answer = answer_text or (
                        "Maaf, agen tidak menghasilkan teks jawaban akhir dari model."
                    )
                    if self.post_answer_hook is not None:
                        final_answer = self.post_answer_hook(final_answer, steps)

                    final_step = ThoughtStep(
                        step_number=step_idx,
                        thought=thought_text or "Menyintesis jawaban akhir berdasarkan seluruh observasi.",
                        action_name=None,
                        action_input=None,
                        action_source="internal",
                        observation=None,
                        is_error=False,
                        is_self_correction=False,
                        latency_ms=(time.perf_counter() - step_start) * 1000.0,
                    )
                    steps.append(final_step)
                    self._emit_step(final_step)

                    if model_content is not None:
                        contents.append(model_content)
                    else:
                        contents.append(types.Content(role="model", parts=[types.Part.from_text(text=final_answer)]))

                    return AgentRunResult(
                        query=query,
                        answer=final_answer,
                        steps=steps,
                        available_tools=available_tools,
                        tool_calls_count=tool_calls_count,
                        self_corrections_count=self_corrections_count,
                        terminated_reason="final_answer",
                        model_name=active_model,
                        total_latency_ms=(time.perf_counter() - run_start) * 1000.0,
                        conversation_history=contents,
                    )

                # Pertahankan candidate.content utuh agar thought_signature Gemini 2.5 tetap valid
                if model_content is not None:
                    contents.append(model_content)

                function_response_parts: list[types.Part] = []
                loop_aborted = False

                for call_idx, fc in enumerate(function_calls):
                    tool_name = str(getattr(fc, "name", "") or "")
                    raw_args = getattr(fc, "args", None)
                    tool_args = dict(raw_args) if isinstance(raw_args, dict) else {}
                    call_id = getattr(fc, "id", None)

                    sig = _canonical_call_signature(tool_name, tool_args)
                    repeat_count = seen_signatures.get(sig, 0) + 1
                    seen_signatures[sig] = repeat_count

                    action_start = time.perf_counter() if call_idx > 0 else step_start

                    if repeat_count > self.max_duplicate_calls:
                        observation = {
                            "status": "error",
                            "tool": tool_name,
                            "error_code": "DUPLICATE_TOOL_CALL_BLOCKED",
                            "message": (
                                f"Panggilan identik ke '{tool_name}' melebihi batas pengulangan "
                                f"({self.max_duplicate_calls} kali). Loop dihentikan untuk mencegah infinite loop."
                            ),
                        }
                        is_error = True
                        source = source_map.get(tool_name, "mcp")
                        loop_aborted = True
                    else:
                        tool_calls_count += 1
                        observation, is_error, source = await self._execute_tool(
                            mcp_client,
                            tool_name,
                            tool_args,
                            source_map,
                        )

                    is_self_correction = previous_step_had_error
                    if is_self_correction:
                        self_corrections_count += 1

                    step_record = ThoughtStep(
                        step_number=step_idx,
                        thought=thought_text if call_idx == 0 else f"Melanjutkan eksekusi paralel: {tool_name}",
                        action_name=tool_name,
                        action_input=tool_args,
                        action_source=source,
                        observation=observation,
                        is_error=is_error,
                        is_self_correction=is_self_correction,
                        latency_ms=(time.perf_counter() - action_start) * 1000.0,
                    )
                    steps.append(step_record)
                    self._emit_step(step_record)
                    previous_step_had_error = is_error

                    function_response_parts.append(
                        types.Part.from_function_response(
                            name=tool_name,
                            response=observation,
                            id=call_id,
                        )
                    )

                contents.append(types.Content(role="user", parts=function_response_parts))

                if loop_aborted:
                    synthesized = await self._synthesize_on_limit(
                        contents,
                        declarations,
                        "loop_detected",
                        active_model,
                    )
                    if self.post_answer_hook is not None:
                        synthesized = self.post_answer_hook(synthesized, steps)
                    return AgentRunResult(
                        query=query,
                        answer=synthesized,
                        steps=steps,
                        available_tools=available_tools,
                        tool_calls_count=tool_calls_count,
                        self_corrections_count=self_corrections_count,
                        terminated_reason="loop_detected",
                        model_name=active_model,
                        total_latency_ms=(time.perf_counter() - run_start) * 1000.0,
                        conversation_history=contents,
                    )

            synthesized = await self._synthesize_on_limit(
                contents,
                declarations,
                "max_steps_reached",
                active_model,
            )
            if self.post_answer_hook is not None:
                synthesized = self.post_answer_hook(synthesized, steps)
            return AgentRunResult(
                query=query,
                answer=synthesized,
                steps=steps,
                available_tools=available_tools,
                tool_calls_count=tool_calls_count,
                self_corrections_count=self_corrections_count,
                terminated_reason="max_steps_reached",
                model_name=active_model,
                total_latency_ms=(time.perf_counter() - run_start) * 1000.0,
                conversation_history=contents,
            )

    def run(
        self,
        query: str,
        conversation_history: list[Any] | None = None,
    ) -> AgentRunResult:
        """Wrapper sinkron untuk menjalankan `arun()` secara aman di berbagai konteks event loop."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.arun(query, conversation_history=conversation_history))

        # Jika dipanggil dari dalam event loop aktif, jalankan di worker thread terpisah
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(asyncio.run, self.arun(query, conversation_history=conversation_history))
            return future.result()
