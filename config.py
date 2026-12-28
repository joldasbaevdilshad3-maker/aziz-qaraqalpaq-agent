import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
DATA_DIR = BASE_DIR / "data"
MEMORY_PATH = DATA_DIR / "memory.json"

DEFAULT_MODEL = "gemini-2.5-flash"
AVAILABLE_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.5-pro",
    "gemini-2.0-flash",
]

PLACEHOLDER_TOKENS = {"", "BOT_TOKEN", "YOUR_BOT_TOKEN", "123456789:ABCdefGHIjklMNOpqrsTUVwxyz"}
PLACEHOLDER_API_KEYS = {"", "GEMINI_KEY", "GEMINI_API_KEY", "YOUR_GEMINI_API_KEY"}


@dataclass
class Settings:
    tg_token: str
    gemini_api_key: str
    model: str = DEFAULT_MODEL
    owner_id: int = 0
    timezone: str = "Asia/Tashkent"


def load_env_file(env_path: Path = ENV_PATH) -> dict[str, str]:
    """Read .env file without external dependencies (Termux-safe)."""
    loaded: dict[str, str] = {}
    if not env_path.exists():
        return loaded
    for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
            val = val[1:-1]
        loaded[key] = val
        if key and key not in os.environ:
            os.environ[key] = val
    return loaded


def save_env_values(values: dict[str, str], env_path: Path = ENV_PATH) -> None:
    """Safely write or update key=value pairs in .env while preserving unrelated entries."""
    existing_lines: list[str] = []
    if env_path.exists():
        existing_lines = env_path.read_text(encoding="utf-8", errors="ignore").splitlines()

    remaining = dict(values)
    new_lines: list[str] = []
    for line in existing_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k = stripped.split("=", 1)[0].strip()
            if k in remaining:
                new_lines.append(f"{k}={remaining.pop(k)}")
                continue
        new_lines.append(line)

    for k, v in remaining.items():
        new_lines.append(f"{k}={v}")

    env_path.write_text("\n".join(new_lines).rstrip() + "\n", encoding="utf-8")
    try:
        os.chmod(env_path, 0o600)
    except OSError:
        pass
    for k, v in values.items():
        os.environ[k] = v


def _verify_telegram_token(token: str) -> tuple[bool, str]:
    url = f"https://api.telegram.org/bot{token}/getMe"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("ok"):
                username = data.get("result", {}).get("username", "bot")
                return True, f"@{username}"
            return False, data.get("description", "Token jaramsız")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 404):
            return False, "Token qáte (Telegram qabıl etpedi)"
        return True, f"Tarmaq eskertpesi (HTTP {exc.code}), saqlandı"
    except Exception as exc:
        return True, f"Internet tekseriw ótkizildi ({exc}), saqlandı"


def _verify_gemini_key(api_key: str) -> tuple[bool, str]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if "models" in data:
                return True, "Gemini API gilti durıs!"
            return False, "API juwabı túsiniksiz"
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 401, 403):
            return False, "Gemini API key qáte yamasa bloklanǵan"
        return True, f"Tarmaq eskertpesi (HTTP {exc.code}), saqlandı"
    except Exception as exc:
        return True, f"Internet tekseriw ótkizildi ({exc}), saqlandı"


def is_valid_configured(settings: Settings) -> bool:
    return (
        settings.tg_token not in PLACEHOLDER_TOKENS
        and settings.gemini_api_key not in PLACEHOLDER_API_KEYS
        and ":" in settings.tg_token
    )


def interactive_termux_setup(force: bool = False, env_path: Path = ENV_PATH) -> Settings:
    """Ask user for Telegram Bot Token, Gemini API key, and options right inside Termux."""
    load_env_file(env_path)

    cur_tg = os.environ.get("TG_TOKEN", "").strip()
    cur_gem = (os.environ.get("GEMINI_API_KEY") or os.environ.get("API_KEY") or "").strip()
    cur_model = os.environ.get("GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    try:
        cur_owner = int(os.environ.get("OWNER_ID", "0").strip() or "0")
    except ValueError:
        cur_owner = 0

    current = Settings(
        tg_token=cur_tg,
        gemini_api_key=cur_gem,
        model=cur_model,
        owner_id=cur_owner,
    )

    if not force and is_valid_configured(current):
        return current

    if not sys.stdin.isatty():
        raise RuntimeError(
            "TG_TOKEN hám GEMINI_API_KEY tabılmadı! Termuxta `python bot.py --setup` arqalı kiritiń."
        )

    print("\n" + "=" * 54)
    print("🤖 AZIZ — Qaraqalpaqsha AI Agent (Termux Sazlaw)")
    print("=" * 54)
    print("Bul giltler bir márte soraladı hám .env faylına saqlanadı.\n")

    # 1. Telegram Bot Token
    while True:
        hint = f" [házirgi: {cur_tg[:10]}...]" if cur_tg and cur_tg not in PLACEHOLDER_TOKENS else ""
        val = input(f"1️⃣ @BotFather dan alınǵan Telegram BOT_TOKEN{hint}: ").strip()
        if not val and cur_tg and cur_tg not in PLACEHOLDER_TOKENS:
            val = cur_tg
        if not val or ":" not in val:
            print("❌ Token formatı qáte (mısalı: 123456:ABC...). Qayta kiritiń.")
            continue
        ok, msg = _verify_telegram_token(val)
        if ok:
            print(f"   ✅ Telegram bot tayar: {msg}")
            cur_tg = val
            break
        print(f"   ❌ {msg}. Qayta tekserip kiritiń.")

    # 2. Gemini API Key
    while True:
        hint = f" [házirgi: {cur_gem[:8]}...]" if cur_gem and cur_gem not in PLACEHOLDER_API_KEYS else ""
        print("\n📌 Gemini API giltin alıw: https://aistudio.google.com/apikey")
        val = input(f"2️⃣ GEMINI_API_KEY kiritiń{hint}: ").strip()
        if not val and cur_gem and cur_gem not in PLACEHOLDER_API_KEYS:
            val = cur_gem
        if not val or val in PLACEHOLDER_API_KEYS:
            print("❌ API key bos bolmawı kerek.")
            continue
        ok, msg = _verify_gemini_key(val)
        if ok:
            print(f"   ✅ {msg}")
            cur_gem = val
            break
        print(f"   ❌ {msg}. Qayta kiritiń.")

    # 3. OWNER_ID
    print("\n📌 Qáwipsizlik: tek ózińiz paydalanıwıńız ushın Telegram ID kiritiń")
    print("   (Bilmeseńiz bos qaldırıp Enter basıń — keyin botta /id hám /qulip arqalı qosasań)")
    owner_raw = input(f"3️⃣ OWNER_ID [Enter = {cur_owner or 'hámmege ashıq'}]: ").strip()
    if owner_raw:
        try:
            cur_owner = int(owner_raw)
        except ValueError:
            print("⚠️ San emes, hámmege ashıq (0) etip qaldırıldı.")
            cur_owner = 0

    # 4. Model tanlaw
    print("\n📌 Gemini Modelin tańlań:")
    for idx, m in enumerate(AVAILABLE_MODELS, 1):
        rec = " (Usınıs etiledi)" if idx == 1 else ""
        print(f"   {idx}. {m}{rec}")
    model_raw = input(f"4️⃣ Tańlaw (1-{len(AVAILABLE_MODELS)} yamasa atı) [Enter = {cur_model}]: ").strip()
    if model_raw.isdigit() and 1 <= int(model_raw) <= len(AVAILABLE_MODELS):
        cur_model = AVAILABLE_MODELS[int(model_raw) - 1]
    elif model_raw:
        cur_model = model_raw

    save_env_values(
        {
            "TG_TOKEN": cur_tg,
            "GEMINI_API_KEY": cur_gem,
            "OWNER_ID": str(cur_owner),
            "GEMINI_MODEL": cur_model,
            "TIMEZONE": "Asia/Tashkent",
        },
        env_path=env_path,
    )

    print("\n✅ Barlıq giltler .env faylına saqlandı! Keyingi márte qayta soralmaydı.")
    print("💡 Giltlerdi ózgertiw ushın: python bot.py --setup")
    print("=" * 54 + "\n")

    return Settings(
        tg_token=cur_tg,
        gemini_api_key=cur_gem,
        model=cur_model,
        owner_id=cur_owner,
    )
