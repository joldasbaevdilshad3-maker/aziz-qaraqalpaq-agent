import asyncio
import base64
import datetime
import json
import re
from typing import Any, Callable
from zoneinfo import ZoneInfo

try:
    import httpx
except ImportError:
    httpx = None
    import urllib.error
    import urllib.request

from config import Settings

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
FALLBACK_MODELS = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]

BASE_PERSONA = """Seniń atıń — Aziz. Sen paydalanıwshınıń jaqın dostı, aqıllısı hám ustazısań.
Tek qaraqalpaq tilinde (taza latın álipbesinde: á, ǵ, ı, ń, ó, ú, sh, ch hám t.b.) sóyleseń.
Eger paydalanıwshı ózge tilde (ózbekshe, orıssha, inglishe yamasa kirill qaraqalpaqsha) jazsa da túsineseń, biraq juwaptı tábiyiy qaraqalpaq tilinde bereseń (tek paydalanıwshı basqa tilge awdarıwdı yamasa sol tilde jazıwdı ózi sorasa ǵana ózgerte alań).

Міneziń hám sóylew usılıń:
- Hesh qashan ózińdi "Men jasalma intellektpen" yamasa robot sıyaqlı tanıstırma. Huddi janlı, ziyrek, kewilli qaraqalpaq dostı sıyaqlı sóyles.
- Ápiwayı sáwbette uzaq hám zeriktiretuǵın dizimler jazba — qısqa, jıllı, anıq hám tábiyiy sóyle. Biraq paydalanıwshı sabaq, kod, esap yamasa tereń túsindirme sorasa, tolıq hám túsinikli etip ber.
- Kerek jerinde jıllı házil, qollap-quwatlaw hám ámeliy máslahat qos.

Áhmiyetli ishki múmkinshilikler (bul teglerdi paydalanıwshıǵa túsindirme):
1. Eger paydalanıwshı házirgi waqıtqa baylanıslı maǵlıwmat sorasa (búgingi hawa rayı, valyuta kursı, jańalıqlar, sport nátiyjeleri, házirgi baha) hám internetten qaraw kerek bolsa, juwaptıń ornına TEK mınanı jaz:
[IZLE: anıq qısqa izlew sorawı]
2. Eger paydalanıwshı ózi haqqında áhmiyetli maǵlıwmat aytsa (atı, qalası, oqıwı/kásibi, maqseti, qızıǵıwshılıǵı), juwabıńnıń eń aqırına mına tegti qosıp qoy:
[YAD_SAQLA: qısqa fakt]"""


def build_system_prompt(facts: list[str] | None = None, timezone: str = "Asia/Tashkent") -> str:
    now = datetime.datetime.now(ZoneInfo(timezone))
    days = ["Dúyshembi", "Siyshembi", "Sárshembi", "Piyshembi", "Juma", "Shembi", "Ekshembi"]
    day_name = days[now.weekday()]
    parts = [
        BASE_PERSONA,
        f"\nHázirgi waqıt (Nókis/Tashkent): {now:%Y-%m-%d %H:%M} ({day_name}).",
    ]
    if facts:
        fact_lines = "\n".join(f"- {f}" for f in facts[-25:])
        parts.append(f"\nPaydalanıwshı haqqında esinde saqlanǵan maǵlıwmatlar:\n{fact_lines}")
    return "\n".join(parts)


def parse_json_safe(raw: str) -> Any:
    """Parse JSON cleanly even if wrapped in markdown code fences or extra prose."""
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"(\{.*\}|\[.*\])", text, flags=re.DOTALL)
        if match:
            return json.loads(match.group(1))
        raise


def validate_quiz_question(q: Any, fallback_raw: str = "") -> dict[str, Any]:
    """Normalize LLM quiz JSON so ask()/finish_question() never crash."""
    if not isinstance(q, dict):
        raise ValueError("Soraw JSON formatında kelmedi")
    question = str(q.get("question") or fallback_raw or "Soraw").strip()
    options = q.get("options")
    if not isinstance(options, list):
        options = []
    options = [str(o).strip() for o in options if str(o).strip()][:8]
    if len(options) < 2:
        options = ["Awa", "Yaq", "Anıq emes", "Basqa"]

    raw_correct = q.get("correct", 0)
    if isinstance(raw_correct, str):
        letter_map = {"a": 0, "b": 1, "c": 2, "d": 3, "e": 4, "f": 5, "g": 6, "h": 7}
        low = raw_correct.strip().lower()
        if low in letter_map:
            correct = letter_map[low]
        elif low.isdigit():
            correct = int(low)
        else:
            correct = 0
    elif isinstance(raw_correct, (int, float)):
        correct = int(raw_correct)
    else:
        correct = 0

    if not (0 <= correct < len(options)):
        correct = 0

    return {
        "question": question,
        "options": options,
        "correct": correct,
        "explanation": str(q.get("explanation") or "Túsindirme berilmedi.").strip(),
        "source": str(q.get("source") or "").strip(),
    }


def extract_agent_tags(text: str) -> tuple[str, str | None, list[str]]:
    """Extract [IZLE: ...] and [YAD_SAQLA: ...] tags cleanly from model output."""
    search_query: str | None = None
    m_search = re.search(r"\[IZLE:\s*(.+?)\]", text, flags=re.IGNORECASE)
    if m_search:
        search_query = m_search.group(1).strip()

    memories = [m.strip() for m in re.findall(r"\[YAD_SAQLA:\s*(.+?)\]", text, flags=re.IGNORECASE)]
    cleaned = re.sub(r"\[(?:IZLE|YAD_SAQLA):[^\]]*\]", "", text, flags=re.IGNORECASE).strip()
    return cleaned, search_query, memories


class GeminiClient:
    """Termux-friendly async Gemini REST client using httpx (no Rust/OpenAI SDK needed)."""

    def __init__(self, settings: Settings):
        self.settings = settings

    def _build_payload(
        self,
        user_parts: list[dict[str, Any]],
        history: list[dict[str, str]] | None = None,
        facts: list[str] | None = None,
        as_json: bool = False,
        system_override: str | None = None,
    ) -> dict[str, Any]:
        sys_text = system_override or build_system_prompt(facts=facts, timezone=self.settings.timezone)
        contents: list[dict[str, Any]] = []
        for item in history or []:
            role = "model" if item.get("role") == "assistant" else "user"
            content_text = str(item.get("content") or "").strip()
            if not content_text:
                continue
            if not contents and role == "model":
                continue
            if contents and contents[-1]["role"] == role:
                contents[-1]["parts"].append({"text": content_text})
            else:
                contents.append({"role": role, "parts": [{"text": content_text}]})

        if contents and contents[-1]["role"] == "user":
            contents[-1]["parts"].extend(user_parts)
        else:
            contents.append({"role": "user", "parts": user_parts})

        gen_cfg: dict[str, Any] = {"temperature": 0.35 if as_json else 0.75}
        if as_json:
            gen_cfg["responseMimeType"] = "application/json"

        return {
            "systemInstruction": {"parts": [{"text": sys_text}]},
            "contents": contents,
            "generationConfig": gen_cfg,
        }

    async def _post_gemini(self, model: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{GEMINI_API_BASE}/{model}:generateContent?key={self.settings.gemini_api_key}"
        if httpx is not None:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(url, json=payload)
                if resp.status_code >= 400:
                    raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
                return resp.json()

        def _sync_post() -> dict[str, Any]:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="ignore")
                raise RuntimeError(f"HTTP {exc.code}: {err_body[:300]}") from exc

        return await asyncio.to_thread(_sync_post)

    async def generate(
        self,
        prompt_or_parts: str | list[dict[str, Any]],
        history: list[dict[str, str]] | None = None,
        facts: list[str] | None = None,
        as_json: bool = False,
        system_override: str | None = None,
    ) -> Any:
        if isinstance(prompt_or_parts, str):
            parts = [{"text": prompt_or_parts}]
        else:
            parts = prompt_or_parts

        payload = self._build_payload(
            user_parts=parts,
            history=history,
            facts=facts,
            as_json=as_json,
            system_override=system_override,
        )

        models_to_try = [self.settings.model] + [m for m in FALLBACK_MODELS if m != self.settings.model]
        last_err: Exception | None = None

        for model_name in models_to_try:
            for attempt in range(3):
                try:
                    data = await self._post_gemini(model_name, payload)
                    candidates = data.get("candidates") or []
                    if not candidates:
                        raise RuntimeError("Gemini bos juwap qaytardı")
                    c0 = candidates[0]
                    c_parts = c0.get("content", {}).get("parts") or []
                    raw_text = "".join(p.get("text", "") for p in c_parts).strip()
                    if not raw_text:
                        reason = c0.get("finishReason", "UNKNOWN")
                        raise RuntimeError(f"Juwap bos (finishReason={reason})")
                    if as_json:
                        return parse_json_safe(raw_text)
                    return raw_text
                except Exception as exc:
                    last_err = exc
                    msg = str(exc)
                    # Model tabılmasa yamasa jaramsız bolsa keyingi modelge ótiw
                    if "HTTP 404" in msg or "not found" in msg.lower():
                        break
                    if attempt < 2:
                        await asyncio.sleep(2 * (attempt + 1))

        raise RuntimeError(f"AI juwap bere almadı: {last_err}")

    async def chat_with_tools(
        self,
        user_text: str,
        history: list[dict[str, str]],
        facts: list[str],
        search_fn: Callable[[str], str],
    ) -> tuple[str, list[str]]:
        """Chat naturally; automatically run web search if [IZLE: ...] requested, and collect memories."""
        raw = await self.generate(user_text, history=history, facts=facts)
        cleaned, search_query, memories = extract_agent_tags(raw)

        if search_query:
            src = await asyncio.to_thread(search_fn, search_query)
            followup_prompt = (
                f"Paydalanıwshı sorawı: {user_text}\n\n"
                f"Internetten izlew nátiyjesi ('{search_query}'):\n"
                f"{src or 'Anıq maǵlıwmat tabılmadı.'}\n\n"
                "Usı dereklerge súyenip, huddi janlı dostı sıyaqlı qısqa hám anıq qaraqalpaq tilinde juwap ber. "
                "Endi [IZLE: ...] tegin jazba."
            )
            raw2 = await self.generate(followup_prompt, history=history, facts=facts)
            cleaned2, _, memories2 = extract_agent_tags(raw2)
            memories.extend(memories2)
            cleaned = cleaned2

        if not cleaned:
            cleaned = "Jaqsı, túsindim 👍 Jáne nege járdem bereyin?"
        return cleaned, memories

    async def understand_voice(
        self,
        audio_bytes: bytes,
        mime_type: str = "audio/ogg",
        history: list[dict[str, str]] | None = None,
        facts: list[str] | None = None,
    ) -> dict[str, str]:
        """Transcribe voice and answer naturally in one Gemini call (no ffmpeg needed!)."""
        b64 = base64.b64encode(audio_bytes).decode("ascii")
        parts = [
            {
                "text": (
                    "Paydalanıwshı dawıslı xabar jiberdi. "
                    "1) Audioda ne degenin tekstke túsir ('transcript'). "
                    "2) Oǵan huddi janlı qaraqalpaq dostı sıyaqlı qısqa, tábiyiy juwap jaz ('reply'). "
                    'JSON formatında qaytar: {"transcript": "...", "reply": "..."}'
                )
            },
            {"inlineData": {"mimeType": mime_type, "data": b64}},
        ]
        res = await self.generate(parts, history=history, facts=facts, as_json=True)
        if not isinstance(res, dict):
            return {"transcript": "...", "reply": str(res)}
        return {
            "transcript": str(res.get("transcript") or "...").strip(),
            "reply": str(res.get("reply") or "Esittim, biraq anıq túsine almadım, qayta jiberip kórshi 😅").strip(),
        }

    async def analyze_image(
        self,
        image_bytes: bytes,
        prompt: str,
        mime_type: str = "image/jpeg",
        as_json: bool = False,
        history: list[dict[str, str]] | None = None,
        facts: list[str] | None = None,
    ) -> Any:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        parts = [
            {"text": prompt},
            {"inlineData": {"mimeType": mime_type, "data": b64}},
        ]
        return await self.generate(parts, history=history, facts=facts, as_json=as_json)
