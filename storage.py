import json
from pathlib import Path
from typing import Any

from config import DATA_DIR, MEMORY_PATH


def _default_chat_state() -> dict[str, Any]:
    return {
        "history": [],
        "facts": [],
        "notes": [],
        "quiz": None,
        "stats": {"ok": 0, "bad": 0},
        "wrong": [],
        "remind": None,
        "remind_text": "Shınıǵıw waqtı boldı! 📚 /qateler",
        "last_remind_date": None,
    }


class JsonStore:
    """Atomic JSON persistence for Termux (replaces fragile PicklePersistence)."""

    def __init__(self, path: Path = MEMORY_PATH):
        self.path = Path(path)
        self.data: dict[str, Any] = {"chats": {}}
        self.load()

    def load(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.data = {"chats": {}}
            self.save()
            return
        try:
            parsed = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict) and isinstance(parsed.get("chats"), dict):
                self.data = parsed
            else:
                self.data = {"chats": {}}
        except Exception:
            self.data = {"chats": {}}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def chat(self, chat_id: int | str) -> dict[str, Any]:
        key = str(chat_id)
        if key not in self.data["chats"]:
            self.data["chats"][key] = _default_chat_state()
        else:
            defaults = _default_chat_state()
            for dk, dv in defaults.items():
                self.data["chats"][key].setdefault(dk, dv)
        return self.data["chats"][key]

    def add_history(self, chat_id: int | str, user_text: str, assistant_text: str) -> None:
        c = self.chat(chat_id)
        c["history"].append({"role": "user", "content": user_text})
        c["history"].append({"role": "assistant", "content": assistant_text})
        if len(c["history"]) > 40:
            c["history"] = c["history"][-40:]
        self.save()

    def add_fact(self, chat_id: int | str, fact: str) -> bool:
        clean = " ".join(fact.split()).strip()
        if not clean:
            return False
        c = self.chat(chat_id)
        facts: list[str] = c["facts"]
        lowered = {f.lower() for f in facts}
        if clean.lower() in lowered:
            return False
        facts.append(clean[:200])
        if len(facts) > 30:
            c["facts"] = facts[-30:]
        self.save()
        return True

    def clear_facts(self, chat_id: int | str) -> None:
        c = self.chat(chat_id)
        c["facts"] = []
        self.save()

    def add_note(self, chat_id: int | str, text: str) -> dict[str, Any]:
        c = self.chat(chat_id)
        notes: list[dict[str, Any]] = c["notes"]
        next_id = max((n.get("id", 0) for n in notes), default=0) + 1
        note = {"id": next_id, "text": text.strip()[:400], "done": False}
        notes.append(note)
        self.save()
        return note

    def toggle_or_delete_note(self, chat_id: int | str, note_id: int, delete: bool = False) -> bool:
        c = self.chat(chat_id)
        notes: list[dict[str, Any]] = c["notes"]
        for idx, n in enumerate(notes):
            if n.get("id") == note_id:
                if delete:
                    notes.pop(idx)
                else:
                    n["done"] = not n.get("done", False)
                self.save()
                return True
        return False

    def clear_chat_memory(self, chat_id: int | str, keep_facts: bool = True) -> None:
        c = self.chat(chat_id)
        facts = c.get("facts", []) if keep_facts else []
        notes = c.get("notes", []) if keep_facts else []
        self.data["chats"][str(chat_id)] = _default_chat_state()
        self.data["chats"][str(chat_id)]["facts"] = facts
        self.data["chats"][str(chat_id)]["notes"] = notes
        self.save()

    def all_reminders(self) -> list[tuple[int, str, str]]:
        out: list[tuple[int, str, str]] = []
        for cid, cdata in self.data.get("chats", {}).items():
            hhmm = cdata.get("remind")
            if hhmm:
                try:
                    out.append((int(cid), hhmm, cdata.get("remind_text") or "Shınıǵıw waqtı boldı! 📚"))
                except ValueError:
                    continue
        return out
