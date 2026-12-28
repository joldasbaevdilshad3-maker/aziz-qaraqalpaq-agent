# 🤖 Aziz — Qaraqalpaqsha AI Agent (Termux & Telegram)

Huddi janlı adamday **taza qaraqalpaq tilinde (latın álipbesinde)** sóylesetuǵın, oqıtatuǵın, dawıs hám súwretti túsinetuǵın, hújjetlerden test dúzetuǵın hám internetten maǵlıwmat izleytuǵın jeke AI Telegram agent.

## ✨ Imkaniyatları hám Jaqsılanıwları
- **🔑 Termuxtan avtomatik sazlaw:** `python3 bot.py` birinshi márte iske túskende `TG_TOKEN`, `GEMINI_API_KEY`, `OWNER_ID` hám modeldi **Termux ekranınıń ózinen sorap**, tekserip `.env` faylına saqlaydı. Keyin qayta soramaydı (`python3 bot.py --setup` arqalı ózgertiwge boladı).
- **💬 Janlı qaraqalpaqsha sáwbet + Avtomatik Yad:** Atıńızdı, qalańızdı, qızıǵıwshılıǵıńızdı esinde saqlaydı (`/yad`).
- **🔎 Avtomatik hám qolda internet izlew:** Búgingi hawa rayı, kurs, jańalıqlar soralǵanda avtomatik internetten qarap juwap beredi (`/izle`). Silteme (`https://...`) jiberseńiz betti oqıp qısqasha aytıp beredi.
- **🎤 Dawıslı xabarlar (`ffmpeg` siz!):** Termuxta `ffmpeg` ornatpastan-aq Telegram dawıslı xabarların tikkeley túsinedi hám qaraqalpaqsha juwap beredi.
- **📄 Fayl hám Súwret aqılı:** PDF, DOCX (`lxml` siz de isleydi!), TXT, kod fayllar yamasa súwret jiberseńiz:
  - Kapshn (tekst) jazsańız — dárhal sorawıńızǵa juwap beredi;
  - Bos jiberseńiz — `📝 Test dúziw`, `📖 Qısqasha mazmun`, `💡 Túsindiriw`, `🌐 Qaraqalpaqshaǵa awdarıw` túymelerin usınadı.
- **❓ Interaktiv Test hám Qáteler menen islesiw:** `/test tema [sanı]`, `💡 Máslahat`, `⏭ Ótkiziw`, `/qateler`, `/statistika`.
- **📝 Jeke Jazbalar hám Esletpeler:** `/jazba` (inline `✅` / `🗑` túymeleri menen) hám `/eslet 20:00` (Nókis/Tashkent waqtı boyınsha kúnlik esletpe).
- **🔒 Qáwipsizlik hám Model tańlaw:** Botta `/qulip` arqalı tek ózińizge qulıplaw hám `/model` arqalı AI modelin almastırıw.

## 📱 Termuxta ornatıw hám iske tushiriw

1. Termuxta GitHubtan tartıp alıń:
```bash
pkg update && pkg upgrade -y
pkg install python git -y
git clone https://github.com/joldasbaevdilshad3-maker/aziz-qaraqalpaq-agent.git
cd aziz-qaraqalpaq-agent
```

2. Kitapxanalardı ornatıp, bottı iske túsiriń:
```bash
bash install.sh
```
Yamasa qolda:
```bash
pip install -r requirements.txt
python3 bot.py
```

3. Terminalda soralǵan jerine:
- `@BotFather` dan alǵan **BOT_TOKEN** di,
- [Google AI Studio](https://aistudio.google.com/apikey) dan alǵan **GEMINI_API_KEY** di kirgiziń.

Tayyar! Endi Telegramda botıńızǵa `/start` jazıń.

### 💡 Paydalı buyrıqlar (Termuxta)
- Giltlerdi qayta kiritiw: `python3 bot.py --setup`
- Testlerdi tekseriw: `python3 -m unittest discover -s tests -v`
