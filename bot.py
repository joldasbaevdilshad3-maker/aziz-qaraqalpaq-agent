import argparse
import asyncio
import datetime
import os
import random
import sys
import tempfile
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from telegram import BotCommand, InlineKeyboardButton as Btn, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from ai_client import GeminiClient, validate_quiz_question
from config import AVAILABLE_MODELS, Settings, interactive_termux_setup, save_env_values
from storage import JsonStore
from tools import (
    SUPPORTED_DOC_EXTS,
    extract_urls,
    fetch_url_text,
    parse_reminder_time,
    read_document_text,
    split_message,
    web_search,
)

settings: Settings
store: JsonStore
ai: GeminiClient


def is_authorized(update: Update) -> bool:
    if not settings.owner_id:
        return True
    user = update.effective_user
    return bool(user and user.id == settings.owner_id)


async def reject_if_unauthorized(update: Update) -> bool:
    if is_authorized(update):
        return False
    if update.callback_query:
        await update.callback_query.answer("Bul bot jeke paydalanıw ushın qulıplanǵan 🔒", show_alert=True)
    elif update.effective_chat:
        await update.effective_chat.send_message(
            "Keshirersiz, bul bot tek iyesi ushın qulıplanǵan 🔒\n"
            f"Sizdiń ID: {update.effective_user.id if update.effective_user else '-'}"
        )
    return True


async def send(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    chat_id = update.effective_chat.id
    chunks = split_message(text)
    for idx, chunk in enumerate(chunks):
        try:
            await context.bot.send_chat_action(chat_id, "typing")
        except Exception:
            pass
        await asyncio.sleep(min(len(chunk) * 0.006, 1.0))
        markup = reply_markup if idx == len(chunks) - 1 else None
        await context.bot.send_message(chat_id, chunk, reply_markup=markup)


# ==================== QUIZ SYSTEM ====================

async def start_quiz(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    questions: list[str] | None,
) -> None:
    chat_id = update.effective_chat.id
    clean_qs = [str(q).strip() for q in (questions or []) if str(q).strip()]
    if not clean_qs:
        await send(update, context, "Soraw tabılmadı 🤷 Basqa tema yamasa fayl jiberip kór.")
        return

    c = store.chat(chat_id)
    c["quiz"] = {"questions": clean_qs, "index": 0, "score": 0, "current": None}
    store.save()
    await send(update, context, f"{len(clean_qs)} soraw tayar. Basladıq! 💪")
    await ask_next_question(update, context)


async def ask_next_question(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    c = store.chat(chat_id)
    quiz = c.get("quiz")
    if not quiz:
        return

    i = quiz["index"]
    qs = quiz["questions"]
    if i >= len(qs):
        total = len(qs)
        score = quiz["score"]
        wrong_count = len(c.get("wrong", []))
        c["quiz"] = None
        store.save()
        msg = f"🎉 Tamam! Nátiyje: {score}/{total}"
        if wrong_count:
            msg += f"\n🔁 Qátelerdi qaytalaw ushın: /qateler ({wrong_count} soraw)"
        await send(update, context, msg)
        return

    raw_q = qs[i]
    src = await asyncio.to_thread(web_search, raw_q, 3)
    raw_json = await ai.generate(
        f"""Soraw: {raw_q}
Internet maǵlıwmatı:
{src or 'Tabılmadı'}
Durıs juwaptı anıqla. Maǵlıwmat jetkiliksiz bolsa, óz bilimińe súyen.
JSON formatında qaytar:
{{
  "question": "soraw qaraqalpaqsha, variantlarsız",
  "options": ["4 variant; eger sorawda variantlar bolsa solardı al"],
  "correct": 0,
  "explanation": "qısqa túsindirme qaraqalpaqsha",
  "source": "silteme yamasa bos string"
}}
correct — durıs varianttıń 0 den baslanǵan nomeri.""",
        facts=c.get("facts"),
        as_json=True,
    )
    q = validate_quiz_question(raw_json, fallback_raw=raw_q)
    q["raw"] = raw_q
    q["tries"] = 0
    quiz["current"] = q
    store.save()

    letters = "ABCDEFGH"
    opts = q["options"][:8]
    text = f"❓ {i + 1}/{len(qs)}\n\n{q['question']}\n\n" + "\n".join(
        f"{letters[n]}) {o}" for n, o in enumerate(opts)
    )
    opt_row = [Btn(letters[n], callback_data=f"quiz:{i}:{n}") for n in range(len(opts))]
    buttons = [
        opt_row[:4],
        *([opt_row[4:]] if len(opt_row) > 4 else []),
        [
            Btn("💡 Máslahat", callback_data=f"quiz_hint:{i}"),
            Btn("⏭ Ótkiziw", callback_data=f"quiz_skip:{i}"),
            Btn("🛑 Toqtatıw", callback_data="quiz_stop"),
        ],
    ]
    await send(update, context, text, reply_markup=InlineKeyboardMarkup(buttons))


async def finish_question(update: Update, context: ContextTypes.DEFAULT_TYPE, ok: bool) -> None:
    chat_id = update.effective_chat.id
    c = store.chat(chat_id)
    quiz = c.get("quiz")
    if not quiz or not quiz.get("current"):
        return

    q = quiz["current"]
    quiz["current"] = None
    stats = c.setdefault("stats", {"ok": 0, "bad": 0})
    wrong = c.setdefault("wrong", [])

    if ok and q["tries"] == 0:
        quiz["score"] += 1
        stats["ok"] += 1
        if q["raw"] in wrong:
            wrong.remove(q["raw"])
    else:
        stats["bad"] += 1
        if q["raw"] not in wrong:
            wrong.append(q["raw"])

    correct_text = q["options"][q["correct"]]
    head = "✅ Durıs!" if ok else f"⏭ Durıs juwap: {correct_text}"
    link = f"\n🔗 {q['source']}" if q.get("source") else ""
    quiz["index"] += 1
    store.save()

    await send(update, context, f"{head}\n{q['explanation']}{link}")
    await ask_next_question(update, context)


# ==================== CHAT, FILES, PHOTOS, VOICE ====================

async def reply_chat(update: Update, context: ContextTypes.DEFAULT_TYPE, user_text: str) -> None:
    chat_id = update.effective_chat.id
    c = store.chat(chat_id)
    hist = c.get("history", [])[-20:]
    facts = c.get("facts", [])

    # Eger tekst ishinde silteme bolsa, betti oqıp qosamız
    urls = extract_urls(user_text)
    prompt_text = user_text
    if urls:
        try:
            page_text = await asyncio.to_thread(fetch_url_text, urls[0], 6000)
            if page_text:
                prompt_text = (
                    f"{user_text}\n\n"
                    f"[Siltemedegi bet mazmunı ({urls[0]}):\n{page_text}]"
                )
        except Exception:
            pass

    quiz = c.get("quiz")
    if quiz and quiz.get("current"):
        prompt_text += f"\n\n(Házir test júrip atır: {quiz['current']['question']}. Durıs juwaptı ashpa, tek túsinik ber.)"

    answer, new_memories = await ai.chat_with_tools(
        user_text=prompt_text,
        history=hist,
        facts=facts,
        search_fn=lambda q: web_search(q, 5),
    )

    for mem in new_memories:
        store.add_fact(chat_id, mem)
    store.add_history(chat_id, user_text, answer)
    await send(update, context, answer)


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or await reject_if_unauthorized(update):
        return
    await reply_chat(update, context, update.message.text)


async def on_file(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.document or await reject_if_unauthorized(update):
        return
    doc = update.message.document
    ext = Path(doc.file_name or "").suffix.lower()
    if ext not in SUPPORTED_DOC_EXTS:
        await send(
            update,
            context,
            "Men PDF, DOCX, TXT, MD, CSV, PY, JS hám basqa tekst fayllardı oqıy alaman 📄",
        )
        return

    await send(update, context, "Fayldı oqıp atırman... ⏳")
    with tempfile.TemporaryDirectory() as tmp:
        local_path = os.path.join(tmp, f"file{ext}")
        tg_file = await doc.get_file()
        await tg_file.download_to_drive(local_path)
        text = await asyncio.to_thread(read_document_text, local_path)

    if not text.strip():
        await send(update, context, "Fayldan tekst tabılmadı 🤔 Eger skaner PDF bolsa, betlerdi súwret qılıp jiber.")
        return

    caption = (update.message.caption or "").strip()
    if caption:
        c = store.chat(update.effective_chat.id)
        ans = await ai.generate(
            f"Fayl atı: {doc.file_name}\nPaydalanıwshı sorawı: {caption}\n\nFayl mazmunı:\n{text[:45000]}",
            history=c.get("history", [])[-10:],
            facts=c.get("facts"),
        )
        store.add_history(update.effective_chat.id, f"[{doc.file_name}] {caption}", ans)
        await send(update, context, ans)
        return

    context.chat_data["pending_doc"] = {"name": doc.file_name or "fayl", "text": text[:50000]}
    buttons = InlineKeyboardMarkup(
        [
            [
                Btn("📝 Test dúziw", callback_data="doc:quiz"),
                Btn("📖 Qısqasha mazmun", callback_data="doc:summary"),
            ],
            [
                Btn("💡 Túsindiriw", callback_data="doc:explain"),
                Btn("🌐 Qaraqalpaqshaǵa awdarıw", callback_data="doc:translate"),
            ],
        ]
    )
    await send(
        update,
        context,
        f"📄 «{doc.file_name}» oqıldı ({len(text)} belgi). Neni isleyik?",
        reply_markup=buttons,
    )


async def on_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.photo or await reject_if_unauthorized(update):
        return
    tg_file = await update.message.photo[-1].get_file()
    img_bytes = bytes(await tg_file.download_as_bytearray())
    caption = (update.message.caption or "").strip()
    c = store.chat(update.effective_chat.id)

    if caption:
        ans = await ai.analyze_image(
            img_bytes,
            prompt=caption,
            history=c.get("history", [])[-10:],
            facts=c.get("facts"),
        )
        store.add_history(update.effective_chat.id, f"[Súwret] {caption}", ans)
        await send(update, context, ans)
        return

    context.chat_data["pending_photo"] = img_bytes
    buttons = InlineKeyboardMarkup(
        [
            [Btn("💡 Súwretti túsindiriw / Sheshiw", callback_data="photo:explain")],
            [
                Btn("📝 Test dúziw", callback_data="photo:quiz"),
                Btn("🌐 Tekstti oqıp awdarıw", callback_data="photo:translate"),
            ],
        ]
    )
    await send(update, context, "🖼 Súwretti kórdim! Neni isleyik?", reply_markup=buttons)


async def on_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.voice or await reject_if_unauthorized(update):
        return
    chat_id = update.effective_chat.id
    c = store.chat(chat_id)
    tg_file = await update.message.voice.get_file()
    audio_bytes = bytes(await tg_file.download_as_bytearray())

    result = await ai.understand_voice(
        audio_bytes,
        mime_type="audio/ogg",
        history=c.get("history", [])[-16:],
        facts=c.get("facts"),
    )
    transcript = result["transcript"]
    reply = result["reply"]
    store.add_history(chat_id, f"[Dawıs]: {transcript}", reply)
    await send(update, context, f"🎤 «{transcript}»\n\n{reply}")


# ==================== CALLBACK BUTTONS ====================

async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cq = update.callback_query
    if await reject_if_unauthorized(update):
        return
    await cq.answer()

    chat_id = update.effective_chat.id
    c = store.chat(chat_id)
    data = cq.data or ""

    # 1. Quick Menu shortcuts
    if data == "menu:help":
        await cmd_start(update, context)
        return
    if data == "menu:stats":
        await cmd_stats(update, context)
        return
    if data == "menu:notes":
        await send_notes_list(update, context)
        return
    if data == "menu:facts":
        await cmd_memory(update, context)
        return

    # 2. Document actions
    if data.startswith("doc:"):
        action = data.split(":", 1)[1]
        doc_info = context.chat_data.get("pending_doc")
        if not doc_info:
            await send(update, context, "Fayl yadtan óshken, qayta jiberip kór 📄")
            return
        text = doc_info["text"]
        if action == "quiz":
            await send(update, context, "Fayldan test sorawların tayarlap atırman... ⏳")
            res = await ai.generate(
                'Tómendegi tekstten barlıq yamasa eń áhmiyetli test sorawların variantları menen ajıratıp al (15 ke shekem). '
                'JSON: {"questions": ["..."]}\n\n' + text[:45000],
                facts=c.get("facts"),
                as_json=True,
            )
            await start_quiz(update, context, res.get("questions") if isinstance(res, dict) else [])
        else:
            prompts = {
                "summary": "Usı hújjettiń tiykarǵı mazmunın qısqa hám túsinikli etip qaraqalpaq tilinde aytıp ber:\n\n",
                "explain": "Usı materialdı ápiwayı, adamday til menen túsindirip ber:\n\n",
                "translate": "Usı tekstti tábiyiy qaraqalpaq tiline (latın álipbesine) awdarıp ber:\n\n",
            }
            ans = await ai.generate(prompts[action] + text[:45000], facts=c.get("facts"))
            await send(update, context, ans)
        return

    # 3. Photo actions
    if data.startswith("photo:"):
        action = data.split(":", 1)[1]
        img_bytes = context.chat_data.get("pending_photo")
        if not img_bytes:
            await send(update, context, "Súwret yadtan óshken, qayta jiberip kór 🖼")
            return
        if action == "quiz":
            res = await ai.analyze_image(
                img_bytes,
                prompt='Súwrettegi barlıq sorawlardı variantları menen ajıratıp al. JSON: {"questions": ["..."]}',
                as_json=True,
                facts=c.get("facts"),
            )
            await start_quiz(update, context, res.get("questions") if isinstance(res, dict) else [])
        elif action == "translate":
            ans = await ai.analyze_image(
                img_bytes,
                prompt="Súwrettegi barlıq tekstti oqıp, tábiyiy qaraqalpaq tiline awdarıp ber.",
                facts=c.get("facts"),
            )
            await send(update, context, ans)
        else:
            ans = await ai.analyze_image(
                img_bytes,
                prompt="Bul súwrette ne bar? Eger esap yamasa tapsırma bolsa sheship, ápiwayı etip qaraqalpaqsha túsindirip ber.",
                facts=c.get("facts"),
            )
            await send(update, context, ans)
        return

    # 4. Notes toggle/delete
    if data.startswith("note_done:"):
        nid = int(data.split(":", 1)[1])
        store.toggle_or_delete_note(chat_id, nid, delete=False)
        await send_notes_list(update, context, edit_message=cq.message)
        return
    if data.startswith("note_del:"):
        nid = int(data.split(":", 1)[1])
        store.toggle_or_delete_note(chat_id, nid, delete=True)
        await send_notes_list(update, context, edit_message=cq.message)
        return

    # 5. Long-term memory clear
    if data == "facts:clear":
        store.clear_facts(chat_id)
        await send(update, context, "Esde saqlanǵan jeke maǵlıwmatlar tazalandı 🧹")
        return

    # 6. Model switch
    if data.startswith("model:"):
        new_model = data.split(":", 1)[1]
        settings.model = new_model
        save_env_values({"GEMINI_MODEL": new_model})
        try:
            await cq.edit_message_text(f"✅ Model ózgertildi: {new_model}")
        except Exception:
            await send(update, context, f"✅ Model ózgertildi: {new_model}")
        return

    # 7. Quiz callbacks
    quiz = c.get("quiz")
    if not quiz:
        return

    if data == "quiz_stop":
        c["quiz"] = None
        store.save()
        try:
            await cq.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        await send(update, context, "Test toqtatıldı 👌")
        return

    q = quiz.get("current")
    if not q:
        return

    if data.startswith("quiz_hint:"):
        idx = int(data.split(":", 1)[1])
        if idx != quiz["index"]:
            return
        hint = await ai.generate(
            f"Soraw: {q['question']}\nDurıs juwap: {q['options'][q['correct']]}\n"
            "Juwaptı ASHPASTAN bir kishkene máslahat ber (qaraqalpaqsha).",
            facts=c.get("facts"),
        )
        await send(update, context, f"💡 Máslahat: {hint}")
        return

    if data.startswith("quiz_skip:"):
        idx = int(data.split(":", 1)[1])
        if idx != quiz["index"]:
            return
        try:
            await cq.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        await finish_question(update, context, False)
        return

    if data.startswith("quiz:"):
        _, i_str, n_str = data.split(":")
        i, n = int(i_str), int(n_str)
        if i != quiz["index"]:
            return
        if n == q["correct"]:
            try:
                await cq.edit_message_reply_markup(reply_markup=None)
            except Exception:
                pass
            await finish_question(update, context, True)
        else:
            q["tries"] += 1
            store.save()
            await send(update, context, "❌ Qáte. Jáne oylanıp kór yamasa 💡 Máslahat bas.")


# ==================== COMMANDS ====================

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await reject_if_unauthorized(update):
        return
    name = update.effective_user.first_name if update.effective_user else "dos"
    buttons = InlineKeyboardMarkup(
        [
            [
                Btn("📊 Statistika", callback_data="menu:stats"),
                Btn("📝 Jazbalarım", callback_data="menu:notes"),
            ],
            [Btn("🧠 Men haqqımda yad", callback_data="menu:facts")],
        ]
    )
    await send(
        update,
        context,
        f"Sálem, {name}! 👋 Men Azizben.\n"
        "Men menen huddi dostıńday qaraqalpaqsha sóylese ber — soraw qoy, dawıs jiber, "
        "fayl yamasa súwret tasla, ya silteme jiberseń oqıp beremen.\n\n"
        "📌 Tiykarǵı buyrıqlar:\n"
        "/test tema [sanı] — tema boyınsha test\n"
        "/izle soraw — internetten tez izlew\n"
        "/qateler — qáte bolǵan sorawlardı qaytalaw\n"
        "/jazba tekst — jeke esletpe/task saqlaw\n"
        "/eslet 20:00 [tekst] — kúnlik esletpe\n"
        "/yad — esde saqlanǵan maǵlıwmatlar\n"
        "/model — AI modelin tańlaw\n"
        "/qulip — bottı tek ózińe qulıplaw\n"
        "/toqta — testti toqtatıw\n"
        "/tazala — sáwbet tariyxın tazalaw",
        reply_markup=buttons,
    )


async def cmd_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uid = update.effective_user.id if update.effective_user else 0
    await update.effective_message.reply_text(f"Seniń Telegram ID: {uid}")


async def cmd_lock(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await reject_if_unauthorized(update):
        return
    uid = update.effective_user.id
    if settings.owner_id == uid:
        settings.owner_id = 0
        save_env_values({"OWNER_ID": "0"})
        await send(update, context, "🔓 Bot qulpı ashıldı — endi hámmege ashıq.")
    else:
        settings.owner_id = uid
        save_env_values({"OWNER_ID": str(uid)})
        await send(update, context, f"🔒 Bot tek seniń ID ({uid}) ushın qulıplandı!")


async def cmd_model(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await reject_if_unauthorized(update):
        return
    buttons = InlineKeyboardMarkup(
        [[Btn(f"{'✅ ' if m == settings.model else ''}{m}", callback_data=f"model:{m}")] for m in AVAILABLE_MODELS]
    )
    await send(update, context, f"🤖 Házirgi model: {settings.model}\nQaysısın tańlaysań?", reply_markup=buttons)


async def cmd_test(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await reject_if_unauthorized(update):
        return
    args = list(context.args or [])
    if not args:
        await send(update, context, "Mısalı: /test biologiya yamasa /test tariyx 5")
        return

    count = 5
    if len(args) >= 2 and args[-1].isdigit():
        count = max(1, min(15, int(args.pop())))
    topic = " ".join(args)

    await send(update, context, f"«{topic}» boyınsha {count} soraw tayarlap atırman... ⏳")
    c = store.chat(update.effective_chat.id)
    res = await ai.generate(
        f'"{topic}" teması boyınsha {count} túrli, qızıqlı test sorawın qaraqalpaq tilinde dúz. '
        'JSON formatında qaytar: {"questions": ["..."]}',
        facts=c.get("facts"),
        as_json=True,
    )
    await start_quiz(update, context, res.get("questions") if isinstance(res, dict) else [])


async def cmd_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await reject_if_unauthorized(update):
        return
    query = " ".join(context.args or []).strip()
    if not query:
        await send(update, context, "Mısalı: /izle Aral teńizi")
        return
    await send(update, context, "Internetten izlep atırman... 🔎")
    src = await asyncio.to_thread(web_search, query, 5)
    c = store.chat(update.effective_chat.id)
    ans = await ai.generate(
        f"Soraw: {query}\nDereklar:\n{src or 'Derek tabılmadı'}\n"
        "Qaraqalpaq tilinde qısqa, anıq juwap ber hám paydalı siltemelerdi kórset.",
        facts=c.get("facts"),
    )
    await send(update, context, ans)


async def cmd_wrong(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await reject_if_unauthorized(update):
        return
    wrong = list(store.chat(update.effective_chat.id).get("wrong", []))
    random.shuffle(wrong)
    await start_quiz(update, context, wrong)


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await reject_if_unauthorized(update):
        return
    c = store.chat(update.effective_chat.id)
    s = c.get("stats", {"ok": 0, "bad": 0})
    total = s["ok"] + s["bad"]
    pct = round(100 * s["ok"] / total) if total else 0
    await send(
        update,
        context,
        f"📊 Statistika:\n"
        f"• Jámi sorawlar: {total}\n"
        f"• Birinshi urınıwda durıs: {s['ok']} ({pct}%)\n"
        f"• Qaytalaw kerek: {len(c.get('wrong', []))}\n"
        f"• Saqlanǵan jazbalar: {len(c.get('notes', []))}\n"
        f"• Kúnlik esletpe: {c.get('remind') or 'óshirilgen'}",
    )


async def send_notes_list(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    edit_message=None,
) -> None:
    chat_id = update.effective_chat.id
    notes = store.chat(chat_id).get("notes", [])
    if not notes:
        txt = "📝 Házirshe jazbalar bos.\nQosıw ushın: /jazba Ertenge kitap oqıw"
        if edit_message:
            await edit_message.edit_text(txt)
        else:
            await send(update, context, txt)
        return

    lines = ["📝 Seniń jazbalarıń:\n"]
    kb = []
    for n in notes:
        mark = "✅" if n.get("done") else "▫️"
        lines.append(f"{mark} {n['id']}. {n['text']}")
        kb.append(
            [
                Btn(f"{'↩️' if n.get('done') else '✅'} #{n['id']}", callback_data=f"note_done:{n['id']}"),
                Btn(f"🗑 #{n['id']}", callback_data=f"note_del:{n['id']}"),
            ]
        )
    txt = "\n".join(lines)
    markup = InlineKeyboardMarkup(kb)
    if edit_message:
        try:
            await edit_message.edit_text(txt, reply_markup=markup)
        except Exception:
            pass
    else:
        await send(update, context, txt, reply_markup=markup)


async def cmd_note(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await reject_if_unauthorized(update):
        return
    text = " ".join(context.args or []).strip()
    if not text:
        await send_notes_list(update, context)
        return
    note = store.add_note(update.effective_chat.id, text)
    await send(update, context, f"📝 Saqlandı (#{note['id']}): {note['text']}")


async def cmd_memory(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await reject_if_unauthorized(update):
        return
    chat_id = update.effective_chat.id
    arg = " ".join(context.args or []).strip()
    if arg:
        store.add_fact(chat_id, arg)
        await send(update, context, f"🧠 Esde saqladım: {arg}")
        return

    facts = store.chat(chat_id).get("facts", [])
    if not facts:
        await send(
            update,
            context,
            "🧠 Házirshe sen haqqıńda bólek maǵlıwmat jazıp almadım. "
            "Sáwbet barısında óziń haqqıńda aytsań avtomatik esde saqlayman!",
        )
        return
    body = "🧠 Men esde saqlaǵan maǵlıwmatlar:\n\n" + "\n".join(f"• {f}" for f in facts)
    kb = InlineKeyboardMarkup([[Btn("🧹 Yadtı tazalaw", callback_data="facts:clear")]])
    await send(update, context, body, reply_markup=kb)


# ==================== REMINDERS (JobQueue + Asyncio Fallback) ====================

async def _remind_callback(context: ContextTypes.DEFAULT_TYPE) -> None:
    cid = context.job.chat_id
    c = store.chat(cid)
    txt = c.get("remind_text") or "Shınıǵıw waqtı boldı! 📚 /qateler"
    await context.bot.send_message(cid, f"⏰ Esletpe: {txt}")


def schedule_daily_job(app: Application, chat_id: int, hhmm: str) -> None:
    if not app.job_queue:
        return
    h, m = map(int, hhmm.split(":"))
    for j in app.job_queue.get_jobs_by_name(str(chat_id)):
        j.schedule_removal()
    app.job_queue.run_daily(
        _remind_callback,
        datetime.time(h, m, tzinfo=ZoneInfo(settings.timezone)),
        chat_id=chat_id,
        name=str(chat_id),
    )


async def fallback_reminder_loop(app: Application) -> None:
    """Fallback daily scheduler if python-telegram-bot was installed without [job-queue]."""
    tz = ZoneInfo(settings.timezone)
    while True:
        try:
            now = datetime.datetime.now(tz)
            hhmm_now = now.strftime("%H:%M")
            today = now.strftime("%Y-%m-%d")
            for cid, hhmm, txt in store.all_reminders():
                c = store.chat(cid)
                if hhmm == hhmm_now and c.get("last_remind_date") != today:
                    c["last_remind_date"] = today
                    store.save()
                    try:
                        await app.bot.send_message(cid, f"⏰ Esletpe: {txt}")
                    except Exception:
                        pass
        except Exception:
            pass
        await asyncio.sleep(30)


async def cmd_remind(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await reject_if_unauthorized(update):
        return
    chat_id = update.effective_chat.id
    args = list(context.args or [])
    if not args:
        await send(update, context, "Mısalı: /eslet 20:00 yamasa /eslet 08:30 Kitap oqıw\nÓshiriw: /eslet oshir")
        return

    if args[0].lower() in ("oshir", "óshir", "off", "stop"):
        c = store.chat(chat_id)
        c["remind"] = None
        store.save()
        if context.job_queue:
            for j in context.job_queue.get_jobs_by_name(str(chat_id)):
                j.schedule_removal()
        await send(update, context, "Kúnlik esletpe óshirildi 🔕")
        return

    try:
        hhmm = parse_reminder_time(args[0])
    except ValueError as exc:
        await send(update, context, f"❌ {exc}\nMısalı: /eslet 20:00")
        return

    custom_text = " ".join(args[1:]).strip() or "Shınıǵıw waqtı boldı! 📚 /qateler"
    c = store.chat(chat_id)
    c["remind"] = hhmm
    c["remind_text"] = custom_text
    c["last_remind_date"] = None
    store.save()
    schedule_daily_job(context.application, chat_id, hhmm)
    await send(update, context, f"Kelistik! Hár kúni saat {hhmm} da eslettiremen ⏰\n({custom_text})")


async def cmd_stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await reject_if_unauthorized(update):
        return
    c = store.chat(update.effective_chat.id)
    c["quiz"] = None
    store.save()
    await send(update, context, "Testti toqtattım 👌")


async def cmd_clear(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await reject_if_unauthorized(update):
        return
    chat_id = update.effective_chat.id
    keep_facts = not (context.args and context.args[0].lower() in ("hammisi", "hámmesi", "all"))
    store.clear_chat_memory(chat_id, keep_facts=keep_facts)
    context.chat_data.clear()
    msg = "Sáwbet tariyxı tazalandı 🧹" if keep_facts else "Barlıq yad tolıq tazalandı 🧹"
    await send(update, context, msg)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    print("Qátelik:", context.error)
    if isinstance(update, Update) and update.effective_chat:
        try:
            await context.bot.send_message(
                update.effective_chat.id,
                "Qátelik bolıp qaldı, birazdan qayta urınıp kórshi 😅",
            )
        except Exception:
            pass


async def post_init(app: Application) -> None:
    await app.bot.set_my_commands(
        [
            BotCommand("start", "Baslaw hám tiykarǵı menyu"),
            BotCommand("test", "Tema boyınsha test dúziw"),
            BotCommand("izle", "Internetten izlew"),
            BotCommand("qateler", "Qáte bolǵan sorawlardı qaytalaw"),
            BotCommand("statistika", "Test nátiyjeleri"),
            BotCommand("jazba", "Jeke jazbalar hám wazıypalar"),
            BotCommand("eslet", "Kúnlik esletpe ornatıw"),
            BotCommand("yad", "Agent esde saqlaǵan maǵlıwmatlar"),
            BotCommand("model", "Gemini modelin ózgertiw"),
            BotCommand("qulip", "Bottı tek ózińe qulıplaw"),
            BotCommand("toqta", "Testti toqtatıw"),
            BotCommand("tazala", "Sáwbet yadın tazalaw"),
        ]
    )

    if app.job_queue:
        for cid, hhmm, _ in store.all_reminders():
            schedule_daily_job(app, cid, hhmm)
    else:
        app.create_task(fallback_reminder_loop(app))


def main() -> None:
    global settings, store, ai

    parser = argparse.ArgumentParser(description="Aziz — Qaraqalpaqsha AI Agent")
    parser.add_argument("--setup", "--reset", action="store_true", help="Termuxtan API key hám tokenlerdi qayta kiritiw")
    args = parser.parse_args()

    settings = interactive_termux_setup(force=args.setup)
    store = JsonStore()
    ai = GeminiClient(settings)

    print(f"🚀 Aziz AI Agent iske tústi! Model: {settings.model}")
    if settings.owner_id:
        print(f"🔒 Tek iyesi ushın qulıplanǵan: {settings.owner_id}")
    else:
        print("🌐 Hámmege ashıq (Telegramda /qulip arqalı ózińizge qulıplay alasız)")

    app = Application.builder().token(settings.tg_token).post_init(post_init).build()

    app.add_handler(CommandHandler("id", cmd_id))
    for name, fn in [
        ("start", cmd_start),
        ("komek", cmd_start),
        ("help", cmd_start),
        ("qulip", cmd_lock),
        ("model", cmd_model),
        ("test", cmd_test),
        ("izle", cmd_search),
        ("qateler", cmd_wrong),
        ("statistika", cmd_stats),
        ("jazba", cmd_note),
        ("eslet", cmd_remind),
        ("yad", cmd_memory),
        ("toqta", cmd_stop),
        ("tazala", cmd_clear),
    ]:
        app.add_handler(CommandHandler(name, fn))

    app.add_handler(MessageHandler(filters.Document.ALL, on_file))
    app.add_handler(MessageHandler(filters.PHOTO, on_photo))
    app.add_handler(MessageHandler(filters.VOICE, on_voice))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_error_handler(on_error)

    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
