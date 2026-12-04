"""Threads @ronin.dubai (бывший @fortex__uae): публикация постов и поиск потенциальных клиентов по ключевым словам.

Посты: threads/src/<slug>.json
  {"text": "...", "publish_at": "2026-10-26T09:30+04:00", "status": "approved",
   "image": "threads/img/<file>.jpg" (необязательно), "kind": "стёб|польза|новость|вопрос"}
Поиск: threads/queries.json (список запросов) → threads/leads/<YYYY-MM-DD>.json (новые посты, без повторов).
Ключ: THREADS_TOKEN (секрет GitHub).

python3 tools/threads.py publish   — опубликовать всё, у чего наступило время
python3 tools/threads.py search    — собрать свежие посты по запросам
python3 tools/threads.py refresh   — продлить токен (раз в месяц)
python3 tools/threads.py replies   — диалоги в комментариях под нашими постами
python3 tools/threads.py insights  — статистика постов и аккаунта → threads/stats/
"""
import glob, json, os, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = "https://graph.threads.net/v1.0"
TOKEN = os.environ.get("THREADS_TOKEN", "")
DUBAI = timezone(timedelta(hours=4))
D = os.path.join(ROOT, os.environ.get("THREADS_DIR", "threads"))  # threads-alex: личный аккаунт Александра
TOPIC = "Дубай"  # решение Александра 31.10: все посты с темой «Дубай» (самая большая подборка)


def call(method, path, **params):
    params["access_token"] = TOKEN
    q = urllib.parse.urlencode(params)
    url = f"{API}/{path}"
    req = urllib.request.Request(url + ("?" + q if method == "GET" else ""), data=None if method == "GET" else q.encode(), method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode()[:400]
        raise RuntimeError(f"{e.code} {body}")


def sha():
    import subprocess
    return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()


def recent_posts(limit=25):
    try:
        return call("GET", "me/threads", fields="id,text,timestamp,permalink", limit=limit).get("data", [])
    except Exception as e:
        print("recent posts:", e)
        return []


def norm(t):
    return " ".join((t or "").split())[:120]


def already_posted(text):
    n = norm(text)
    for p in recent_posts():
        if norm(p.get("text")) == n:
            return p
    return None


def dedupe():
    """Удалить повторы наших постов (одинаковый текст): оставляем самый ранний."""
    seen, out = {}, []
    for p in sorted(recent_posts(50), key=lambda x: x.get("timestamp", "")):
        n = norm(p.get("text"))
        if not n:
            continue
        if n in seen:
            try:
                call("DELETE", p["id"])
                out.append({"deleted": p.get("permalink"), "text": n[:60]})
            except Exception as e:
                out.append({"not_deleted": p.get("permalink"), "text": n[:60], "error": str(e)[:200]})
        else:
            seen[n] = p["id"]
    json.dump(out, open(os.path.join(D, "dedupe.json"), "w"), ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))


def continue_threads(st, status_p, now):
    """Самокомментарии-продолжения (тест Александра 11–13.11): в src поле "continue": [{"text", "after_min"}, ...].
    Каждая часть выходит ответом на предыдущую (цепочка под постом), через after_min минут после выхода поста. Не больше одной части за запуск."""
    for f in sorted(glob.glob(os.path.join(D, "src", "*.json"))):
        slug = os.path.basename(f)[:-5]
        src = json.load(open(f, encoding="utf-8"))
        parts = src.get("continue") or []
        info = st.get(slug, {})
        if not parts or not info.get("id") or not info.get("at"):
            continue
        sent = info.get("cont", [])
        if len(sent) >= len(parts):
            continue
        i = len(sent)
        if now < datetime.fromisoformat(info["at"]) + timedelta(minutes=int(parts[i].get("after_min", 30))):
            continue
        prev = sent[-1] if sent else info["id"]
        try:
            c = call("POST", "me/threads", media_type="TEXT", text=parts[i]["text"][:500], reply_to_id=prev)
            time.sleep(3)
            r = call("POST", "me/threads_publish", creation_id=c["id"])
            info.setdefault("cont", []).append(r["id"])
            print("continued", slug, i + 1)
        except Exception as e:
            info.setdefault("cont", []).append(prev)  # не застреваем: пропускаем часть
            info["cont_error"] = str(e)[:200]
            print("continue error", slug, e)
        st[slug] = info
        json.dump(st, open(status_p, "w"), ensure_ascii=False, indent=1)
        return



def publish():
    status_p = os.path.join(D, "status.json")
    st = json.load(open(status_p)) if os.path.exists(status_p) else {}
    now = datetime.now(DUBAI)
    done = 0
    try:
        continue_threads(st, status_p, now)
    except Exception as e:
        print("continue_threads failed", e)
    for f in sorted(glob.glob(os.path.join(D, "src", "*.json"))):
        slug = os.path.basename(f)[:-5]
        src = json.load(open(f, encoding="utf-8"))
        if src.get("status") != "approved" or st.get(slug, {}).get("id") or st.get(slug, {}).get("skipped"):
            continue
        if datetime.fromisoformat(src["publish_at"]) > now:
            continue
        if now - datetime.fromisoformat(src["publish_at"]) > timedelta(hours=6):  # 03.12: опоздавший больше чем на 6 часов пост не выпускаем в случайное время
            st[slug] = {"skipped": "late", "at": now.isoformat(timespec="minutes")}
            json.dump(st, open(status_p, "w"), ensure_ascii=False, indent=1)
            print("skip stale", slug)
            continue
        if done >= 1:  # не больше одного поста за запуск
            break
        gap = int(os.environ.get("MIN_GAP_MIN", "0"))  # личный аккаунт: не выходить сразу после ручного поста Александра
        if gap:
            last = recent_posts(1)
            if last and now - datetime.strptime(last[0]["timestamp"], "%Y-%m-%dT%H:%M:%S%z") < timedelta(minutes=gap):
                print("last post too recent, wait", slug)
                break
        dup = already_posted(src["text"])
        if dup:  # такой текст уже вышел (параллельный запуск): не публикуем второй раз
            st[slug] = {"id": dup["id"], "url": dup.get("permalink", ""), "at": now.isoformat(timespec="minutes"), "dedup": True}
            json.dump(st, open(status_p, "w"), ensure_ascii=False, indent=1)
            print("already posted", slug)
            continue
        params = {"media_type": "TEXT", "text": src["text"][:500]}
        imgs = src.get("images") or []
        if len(imgs) >= 2:  # подборка фото (карусель, до 10 штук)
            base = f"https://raw.githubusercontent.com/fortexglobal/fortex-uae-site/{sha()}/"
            try:
                kids = [call("POST", "me/threads", media_type="IMAGE", is_carousel_item="true", image_url=base + im)["id"] for im in imgs[:10]]
                time.sleep(10)
                params = {"media_type": "CAROUSEL", "text": src["text"][:500], "children": ",".join(kids)}
            except Exception as e:
                st[slug] = {"error": "carousel: " + str(e)[:280], "at": now.isoformat(timespec="minutes")}
                json.dump(st, open(status_p, "w"), ensure_ascii=False, indent=1)
                continue
        elif imgs and not src.get("image"):
            src["image"] = imgs[0]
        if src.get("image") and params["media_type"] == "TEXT":
            params = {"media_type": "IMAGE", "text": src["text"][:500],
                      "image_url": f"https://raw.githubusercontent.com/fortexglobal/fortex-uae-site/{sha()}/{src['image']}"}
        topic = src.get("topic", TOPIC)
        if topic:  # тема публикации (кликабельная «Дубай» рядом с именем): посты с темой получают больше показов
            params["topic_tag"] = topic
        try:
            try:
                c = call("POST", "me/threads", **params)
            except RuntimeError as e:
                if "topic" not in str(e).lower() or "topic_tag" not in params:
                    raise
                print("topic_tag rejected, posting without it:", str(e)[:200])
                params.pop("topic_tag")
                c = call("POST", "me/threads", **params)
            time.sleep(8 if (src.get("image") or imgs) else 2)
            r = call("POST", "me/threads_publish", creation_id=c["id"])
            info = call("GET", r["id"], fields="permalink")
            st[slug] = {"id": r["id"], "url": info.get("permalink", ""), "at": now.isoformat(timespec="minutes")}
            print("published", slug, st[slug]["url"])
            done += 1
        except Exception as e:
            st[slug] = {"error": str(e)[:300], "at": now.isoformat(timespec="minutes")}
            print("error", slug, e)
        json.dump(st, open(status_p, "w"), ensure_ascii=False, indent=1)


def search():
    qs = json.load(open(os.path.join(D, "queries.json"), encoding="utf-8"))
    seen_p = os.path.join(D, "seen.json")
    seen = set(json.load(open(seen_p))) if os.path.exists(seen_p) else set()
    day = datetime.now(DUBAI).date().isoformat()
    out_p = os.path.join(D, "leads", f"{day}.json")
    os.makedirs(os.path.dirname(out_p), exist_ok=True)
    out = json.load(open(out_p)) if os.path.exists(out_p) else []
    since = int(time.time()) - 3 * 86400
    for q in qs[:25]:
        try:
            res = call("GET", "keyword_search", q=q, search_type="RECENT", since=since, limit=25,
                       fields="id,text,username,permalink,timestamp,media_type,has_replies,is_reply")
        except Exception as e:
            print("search", q, e)
            continue
        for p in res.get("data", []):
            if p["id"] in seen or not p.get("text") or p.get("username") in ("fortex__uae", "ronin.dubai"):
                continue
            seen.add(p["id"])
            out.append({"q": q, "id": p["id"], "user": p.get("username", ""), "url": p.get("permalink", ""),
                        "at": p.get("timestamp", ""), "text": p["text"][:1500], "is_reply": p.get("is_reply", False)})
        time.sleep(1)
    json.dump(out, open(out_p, "w"), ensure_ascii=False, indent=1)
    json.dump(sorted(seen)[-5000:], open(seen_p, "w"))
    print("leads", len(out))


ALPHA = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def code_to_id(code):
    n = 0
    for ch in code[:11]:
        n = n * 64 + ALPHA.index(ch)
    return str(n)


def probe():
    out = {}
    pr = json.load(open(os.path.join(D, "probe.json")))
    if isinstance(pr, dict) and pr.get("reply_test"):
        pid = code_to_id(pr["reply_test"])
        try:
            c = call("POST", "me/threads", media_type="TEXT", text="test", reply_to_id=pid)
            out["reply_container"] = c  # контейнер не публикуем, он истечёт сам
        except Exception as e:
            out["reply_container_error"] = str(e)[:400]
        json.dump(out, open(os.path.join(D, "probe_out.json"), "w"), ensure_ascii=False, indent=1)
        print(out)
        return
    for code in json.load(open(os.path.join(D, "probe.json"))):
        pid = code_to_id(code)
        try:
            out[code] = {"id": pid, "ok": call("GET", pid, fields="id,text,username,permalink")}
        except Exception as e:
            out[code] = {"id": pid, "error": str(e)[:300]}
    json.dump(out, open(os.path.join(D, "probe_out.json"), "w"), ensure_ascii=False, indent=1)
    print(out)


REPLY_PROMPT = """Ты Алексей Ронин, ведёшь свой Threads @ronin.dubai (бывший @fortex__uae, с 08.11 аккаунт от лица Алексея, а не компании). Ты живёшь в Дубае и с командой Fortex помогаешь получить Emirates ID: главное Virtual Work, виза на год без компании; ещё счета в банках ОАЭ, рабочие визы, компании. Пиши от первого лица, как живой человек («я», не «мы»). Задача: поддержать разговор так, чтобы людям было приятно и смешно, и пост получал больше активности. Тон: живой, тёплый, с лёгкой иронией, как пишет собеседник (на «ты» или «вы»).
Наш пост: «{post}»
Ветка до этого:
{thread}
Новый комментарий @{user}: «{text}»
Ответь ОДНИМ очень коротким предложением: от 3 до 7 слов, не больше. Это реплика с юмором или лёгкой иронией на то, что сказал человек (согласись, подшути, метко подытожь). Не пересказывай комментарий и не объясняй. Каждый раз строй фразу по-новому: не начинай с «Ага», «Вот это», «Это тоже», «О,», не используй «дорогого стоит», «образ жизни», «признак». Свои недавние ответы (не повторяй их начало и конструкцию): {recent}. Вопросов не задавай, знак «?» не используй. Если человек сам спрашивает про визу, Emirates ID, Virtual Work, счёт или компанию: одна фраза до 7 слов, что всё расскажешь в Telegram @Fortex_Dubai или что всё по ссылке в шапке. Без эмодзи и смайликов, без кавычек, только русские слова, без длинных тире, без хэштегов, без ссылок, без обещаний и цен. Не продавай, если не спрашивают.
Если это спам, реклама, оскорбление, политика или просто одно эмодзи без слов, верни ровно SKIP."""

ALEX = os.path.basename(D) == "threads-alex"

ALEX_PROMPT = """Ты отвечаешь от имени Александра в его личном Threads @aleks___ruso. Он живёт в Дубае, предприниматель, пишет про жизнь, переезд, бизнес и Дубай. Задача: ответы с сарказмом и самоиронией, чтобы людям было смешно и хотелось спорить и отвечать дальше. Сарказм дружеский: подкалываем ситуацию, стереотипы, себя и Дубай, но не унижаем человека, не смеёмся над бедой, болезнью, внешностью, национальностью. Пиши как собеседник (на «ты» или «вы»).
Пост Александра: «{post}»
Ветка до этого:
{thread}
Новый комментарий @{user}: «{text}»
Сначала реши, что это за комментарий:
1) Реклама чужих услуг, продвижение своего канала или аккаунта, «пиши в личку», заработок, крипта, ставки, накрутка, ссылки на чужие проекты, бот или спам, оскорбление, политика, или текст вообще не связан с постом и разговором: верни ровно HIDE.
2) Одно эмодзи без слов или что-то, на что нечего сказать: верни ровно SKIP.
3) Иначе ответь ОДНИМ очень коротким предложением, от 3 до 7 слов, не больше, с сарказмом или иронией на то, что сказал человек. Не пересказывай комментарий и не объясняй шутку. Без кавычек и цитат, без тире. Каждый раз строй фразу по-новому, не повторяй начало и конструкцию своих недавних ответов: {recent}. Вопросов не задавай, знак «?» не используй. Если человек всерьёз спрашивает про ипотеку, рабочую визу, счёт, ВНЖ или компанию в ОАЭ: одна фраза до 7 слов, что разберём его случай в Telegram @Fortex_Dubai. Без эмодзи, только русские слова, без длинных тире, без хэштегов, без ссылок, без цен и обещаний, без мата."""

KW_REPLIES = ["Расскажу в Telegram, ссылка в шапке", "Пиши в Telegram @Fortex_Dubai, объясним",
              "Ссылка в шапке, там всё по шагам", "Жми ссылку в шапке, всё расскажем",
              "Пиши в Telegram @Fortex_Dubai, прикинем вариант", "Ссылка в шапке, объясним без воды"]

KW_REPLIES_FX = ["Ссылка в шапке, там всё про Virtual Work", "Пиши мне в Telegram @Fortex_Dubai, объясню",
                 "Жми ссылку в шапке, там всё по шагам", "Ссылка в шапке, подскажу по твоему паспорту",
                 "Пиши мне в Telegram @Fortex_Dubai, прикинем сроки", "Ссылка в шапке, объясню без воды"]

AD_RE = r"(https?://|t\.me/|www\.|\.ru\b|\.com\b|пиши(те)? в (лс|личку|директ)|в моём (тг|телеграм|профиле)|подпис(ыв)?айтесь|заработ|казино|накрут|бесплатн(ый|ая) (курс|урок|консультац)|оказываю услуг|помогу (открыть|оформить|получить)|наша компания|обращайтесь)"

HOT_WORDS = ("ипотек", "счёт", "счет", "банк", "виз", "emirates", "эмирейтс", "компани", "лиценз", "сколько стоит", "цена", "стоимость", "помогите", "подскажите", "как открыть", "отказ")


def llm(prompt):
    key = os.environ.get("OPENROUTER_API_KEY", "")
    for m in ("anthropic/claude-sonnet-4.5", "openai/gpt-4.1"):
        try:
            req = urllib.request.Request("https://openrouter.ai/api/v1/chat/completions",
                                         data=json.dumps({"model": m, "max_tokens": 200, "messages": [{"role": "user", "content": prompt}]}).encode(),
                                         headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
            return json.loads(urllib.request.urlopen(req, timeout=60).read())["choices"][0]["message"]["content"].strip()
        except Exception as e:
            body = e.read().decode()[:200] if hasattr(e, "read") else ""
            print("llm", m, e, body)
            LLM_ERR.append(f"{m}: {e} {body}")
    return ""


LLM_ERR = []



# ===== Живая логика ответов (решение Александра 10.11) =====
# Не отвечать всем и не оставлять последнее слово везде: случайный лимит 1–3 ответа на человека,
# пропуск «пустых» комментариев и закрывающих реплик, почти без ответов аккаунтам-пустышкам.
import hashlib as _hl
CLOSERS = ("ахах", "хаха", "аха", "хах", "лол", "спасибо", "спс", "благодарю", "да", "ага", "точно", "согласен", "согласна",
           "согласен)", "верно", "именно", "жиза", "факт", "ну да", "это да", "понял", "поняла", "ок", "окей", "+", "++", "плюс", "😂", "🤣", "👍", "🔥", "❤️", "💯")
_PROF = {"ok": None}


def _rnd01(*parts):
    return int(_hl.md5("|".join(parts).encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def user_cap(user, post):
    r = _rnd01("cap", user, str(post))
    return 1 if r < 0.35 else (2 if r < 0.8 else 3)


def followers_of(user):
    """Число подписчиков комментатора (Threads profile_lookup). Если доступа нет, None и больше не пробуем."""
    up = os.path.join(D, "users.json")
    cache = json.load(open(up)) if os.path.exists(up) else {}
    if user in cache:
        return cache[user]
    if _PROF["ok"] is False:
        return None
    try:
        r = call("GET", "profile_lookup", username=user)
        n = r.get("follower_count")
        _PROF["ok"] = True
    except Exception as e:
        print("profile_lookup", user, str(e)[:120])
        _PROF["ok"] = False
        return None
    cache[user] = n
    json.dump(cache, open(up, "w"), ensure_ascii=False)
    return n


def should_skip(c, user, slug, is_followup, n_ours, hot_q):
    """Возвращает причину пропуска или ''. Горячие вопросы (виза, ипотека, счёт, цена) не пропускаем."""
    t = c["text"].strip().lower()
    words = [w for w in __import__("re").sub(r"[^\w\s+]", " ", t).split() if w]
    question = "?" in t
    if hot_q:
        return ""
    if n_ours >= user_cap(user, slug):
        return "cap"
    r = _rnd01("skip", c["id"])
    # закрывающая реплика (смех, спасибо, согласие): оставляем последнее слово человеку
    first = words[0] if words else t
    if is_followup and (len(words) <= 3 or t in CLOSERS or (first in CLOSERS and len(words) <= 6)) and not question:
        return "closer" if r < 0.9 else ""
    # пустышки: мало подписчиков или ник из цифр
    digits = sum(ch.isdigit() for ch in user)
    nf = followers_of(user)
    weak = (nf is not None and nf < 15) or digits >= 5
    if weak and not question:
        return "weak" if (is_followup or r < 0.6) else ""
    # совсем короткий комментарий без вопроса
    if len(words) <= 2 and not question:
        return "short" if r < 0.5 else ""
    # просто случайность, чтобы не отвечать на всё подряд
    if not question:
        return "random" if r < (0.35 if is_followup else 0.15) else ""
    return ""


def replies():
    """Ведём диалоги под НАШИМИ постами за последние 10 дней: отвечаем на комментарии и на ответы нам (до 3 наших ответов одному человеку в ветке)."""
    st = json.load(open(os.path.join(D, "status.json"))) if os.path.exists(os.path.join(D, "status.json")) else {}
    rp = os.path.join(D, "replied.json")
    done = json.load(open(rp)) if os.path.exists(rp) else {}
    hp = os.path.join(D, "hot.json")
    hot = json.load(open(hp)) if os.path.exists(hp) else []
    srcs = {os.path.basename(f)[:-5]: json.load(open(f, encoding="utf-8")) for f in glob.glob(os.path.join(D, "src", "*.json"))}
    me = call("GET", "me", fields="username").get("username", "fortex__uae")
    if ALEX:  # личный аккаунт: все его посты, включая написанные вручную
        st = {}
        for p in recent_posts(30):
            if p.get("text") is None and not p.get("id"):
                continue
            ts = (p.get("timestamp") or "").replace("+0000", "+00:00")
            st[p["id"]] = {"id": p["id"], "at": ts, "url": p.get("permalink", "")}
            srcs[p["id"]] = {"text": p.get("text") or ""}
    hdp = os.path.join(D, "hidden.json")
    hidden = json.load(open(hdp)) if os.path.exists(hdp) else []
    mp = os.path.join(D, "muted.json")  # посты без автоответов: id поста или кусок текста (без регистра)
    muted = [str(m).lower() for m in (json.load(open(mp, encoding="utf-8")) if os.path.exists(mp) else [])]
    sent = 0
    for slug, info in st.items():
        if not info.get("id") or sent >= 8:
            continue
        ptxt = (srcs.get(slug, {}).get("text") or "").lower()
        if any(m == str(info["id"]).lower() or m == slug.lower() or (len(m) >= 4 and m in ptxt) for m in muted):
            continue
        if datetime.now(DUBAI) - datetime.fromisoformat(info["at"]) > timedelta(days=10):
            continue
        try:
            conv = call("GET", f"{info['id']}/conversation", fields="id,text,username,timestamp,hide_status,replied_to", reverse="false")
        except Exception as e:
            print("conversation", slug, e)
            continue
        items = conv.get("data", [])
        by_id = {c["id"]: c for c in items}
        ours = {c["id"] for c in items if c.get("username") == me}
        # 04.12: комментарии, на которые уже есть наш ответ (в т.ч. написанный вручную владельцем), второй раз не отвечаем
        answered = {(c.get("replied_to") or {}).get("id") for c in items if c.get("username") == me}
        for c in items:
            if c["id"] in done or c.get("username") == me or not c.get("text") or c.get("hide_status", "NOT_HUSHED") != "NOT_HUSHED":
                continue
            if c["id"] in answered:
                done[c["id"]] = {"skip": c["text"][:120], "user": c.get("username", ""), "why": "уже ответили вручную"}
                print("skip manual-answered", c.get("username"), c["text"][:60])
                continue
            parent = (c.get("replied_to") or {}).get("id")
            if parent and parent != info["id"] and parent not in ours:
                done[c["id"]] = "not-to-us"  # люди спорят между собой, не встреваем
                continue
            user = c.get("username", "")
            n_ours = sum(1 for k, v in done.items() if isinstance(v, dict) and v.get("user") == user and v.get("post") == slug and v.get("id"))
            if n_ours >= 3:
                done[c["id"]] = "limit"
                continue
            if ALEX and not any(w in c["text"].lower() for w in HOT_WORDS + ("гайд", "ошибк")):
                why = should_skip(c, user, slug, bool(parent and parent != info["id"]), n_ours, False)
                if why:
                    done[c["id"]] = {"skip": c["text"][:120], "user": user, "why": why}
                    print("skip", why, user, c["text"][:60])
                    continue
            chain, p = [], parent
            while p and p in by_id and len(chain) < 6:
                chain.insert(0, f"@{by_id[p].get('username')}: {by_id[p].get('text', '')[:200]}")
                p = (by_id[p].get("replied_to") or {}).get("id")
            recent = [v.get("text", "") for v in done.values() if isinstance(v, dict) and v.get("text")][-6:]
            import re as _r0, random as _rk
            ans = ""
            kw = _r0.sub(r"[^\w\s]", " ", c["text"].lower()).split()
            kw_alex = ALEX and any(w in ("счёт", "счет", "гайд", "ошибки", "ошибок", "ипотека", "ипотеку", "ипотеке", "ипотеки") for w in kw)
            # Fortex (08.11): аккаунт под Virtual Work, слово-триггер ВИЗА (а также ID / Emirates ID)
            kw_fx = (not ALEX) and any(w in ("виза", "визу", "визе", "визы", "id", "айди", "emirates", "эмирейтс") for w in kw)
            if 0 < len(kw) <= 4 and (kw_alex or kw_fx):
                # слово-триггер из делового поста (07.11): ИПОТЕКА / СЧЁТ, без слова гайд (решение Александра)
                ans = _rk.choice(KW_REPLIES if ALEX else KW_REPLIES_FX)
                hot.append({"at": datetime.now(DUBAI).isoformat(timespec="minutes"), "user": user, "text": c["text"][:300], "post": info.get("url", ""), "sent": False, "kw": True})
                try:
                    cont = call("POST", "me/threads", media_type="TEXT", text=ans, reply_to_id=c["id"])
                    time.sleep(3)
                    r = call("POST", "me/threads_publish", creation_id=cont["id"])
                    done[c["id"]] = {"id": r["id"], "user": user, "post": slug, "text": ans, "kw": True}
                    sent += 1
                    print("kw replied", user, ans)
                except Exception as e:
                    done[c["id"]] = "error " + str(e)[:200]
                json.dump(done, open(rp, "w"), ensure_ascii=False, indent=1)
                time.sleep(15)
                continue
            if ALEX and _r0.search(AD_RE, c["text"].lower()) and not any(w in c["text"].lower() for w in ("?", "подскаж", "как ")):
                ans = "HIDE"
            prm = (ALEX_PROMPT if ALEX else REPLY_PROMPT).format(post=srcs.get(slug, {}).get("text", "")[:400], thread="\n".join(chain) or "(нет)",
                                      user=user, text=c["text"][:500], recent=" | ".join(recent) or "(нет)")
            if not (ALEX and ans == "HIDE"):
                ans = llm(prm)
            if ALEX and ans.strip().upper().startswith("HIDE"):
                try:
                    call("POST", f"{c['id']}/manage_reply", hide="true")
                    done[c["id"]] = {"hidden": c["text"][:200], "user": user}
                    hidden.append({"at": datetime.now(DUBAI).isoformat(timespec="minutes"), "user": user, "text": c["text"][:300], "post": info.get("url", "")})
                    print("hidden", user, c["text"][:80])
                except Exception as e:
                    done[c["id"]] = "hide error " + str(e)[:200]
                    print("hide error", e)
                json.dump(done, open(rp, "w"), ensure_ascii=False, indent=1)
                continue
            hot_q = any(w in c["text"].lower() for w in HOT_WORDS)
            lim = 7
            if ans and not ans.upper().startswith("SKIP") and len(ans.split()) > lim:  # слишком длинно: одна попытка переписать
                ans = llm(prm + f"\n\nТвой вариант «{ans}» слишком длинный. Дай одно предложение не длиннее {lim} слов.") or ans
            import re as _r, random as _rnd
            ans = _r.sub(r"\s*[—–]\s*", ", ", ans).strip().strip("«»\"")
            ans = _r.sub(r"\s+([,.!…)])", r"\1", ans)
            if _rnd.random() > 0.1:  # смайлик примерно в 1 ответе из 10
                ans = _r.sub(r"\s*([\U0001F300-\U0001FAFF\u2600-\u27BF]|[:;]-?\)+|\)+$)", "", ans).strip()
            if "?" in ans and not ans.upper().startswith("SKIP"):
                import re as _re
                keep = [x.strip() for x in _re.findall(r"[^.!?…]+[.!?…]*", ans) if x.strip() and "?" not in x]
                ans = " ".join(keep) if keep else ans.replace("?", ".")
            if ans and not ans.upper().startswith("SKIP"):
                first = _r.findall(r"[^.!…]+[.!…]*", ans)
                ans = (first[0] if first else ans).strip()
                w = ans.split()
                if len(w) > lim:
                    ans = " ".join(w[:lim]).rstrip(",;:") 
                ans = ans.rstrip(".")
                ans = _r.sub(r'[«»"„“”‘’\']', "", ans).strip()  # кавычки не ставим нигде (решение Александра 07.11)
            if any(w in c["text"].lower() for w in HOT_WORDS):
                hot.append({"at": datetime.now(DUBAI).isoformat(timespec="minutes"), "user": user, "text": c["text"][:300], "post": info.get("url", ""), "sent": False})
            if not ans:
                print("llm empty, retry later", LLM_ERR[-1:] )
                json.dump({"at": datetime.now(DUBAI).isoformat(timespec="minutes"), "err": LLM_ERR[-2:]}, open(os.path.join(D, "llm_error.json"), "w"), ensure_ascii=False)
                continue  # не помечаем, попробуем в следующий прогон
            if ans.upper().startswith("SKIP"):
                done[c["id"]] = {"skip": c["text"][:120], "user": user}
                continue
            try:
                cont = call("POST", "me/threads", media_type="TEXT", text=ans[:480], reply_to_id=c["id"])
                time.sleep(3)
                r = call("POST", "me/threads_publish", creation_id=cont["id"])
                done[c["id"]] = {"id": r["id"], "user": user, "post": slug, "text": ans}
                sent += 1
                print("replied", user, ans)
            except Exception as e:
                done[c["id"]] = "error " + str(e)[:200]
                print("reply error", e)
            json.dump(done, open(rp, "w"), ensure_ascii=False, indent=1)
            time.sleep(15)
    json.dump(done, open(rp, "w"), ensure_ascii=False, indent=1)
    json.dump(hot[-200:], open(hp, "w"), ensure_ascii=False, indent=1)
    if ALEX:
        json.dump(hidden[-300:], open(hdp, "w"), ensure_ascii=False, indent=1)
    print("replies sent", sent)
    try:
        boost()
    except Exception as e:
        print("boost failed", e)


BOOST_VIEWS = 300   # решение Александра 11.11: пост набрал 300+ просмотров за первые часы
BOOST_HOURS = 6
BOOST_PROMPT = """Ты Алексей Ронин, живёшь в Дубае и со своей командой помогаешь получить Emirates ID. Под твоим постом в Threads много людей, и ты оставляешь под ним свой комментарий: связать тему поста с Virtual Work и дать ссылку.
Пост: «{post}»
Что такое Virtual Work: резидентская виза ОАЭ на год и Emirates ID без компании, без спонсора и без зарплаты в ОАЭ, от человека только паспорт и фото. Emirates ID главный документ в Дубае: аренда на год, банк, номер телефона, не нужно носить паспорт.
Напиши ОДИН короткий комментарий от первого лица, 1–2 предложения, до 25 слов, начни с «Кстати,» и с лёгкой иронией свяжи с темой поста, затем ссылка fortex-uae.com/virtual-work/ последней строкой. Без цен, без обещаний, без эмодзи, без хэштегов, без кавычек, без длинных тире, без слова «профиль». Верни только текст комментария."""
BOOST_FALLBACK = ["Кстати, самое простое в Дубае оказалось получить Emirates ID без компании. Как это устроено:\nfortex-uae.com/virtual-work/",
                  "Кстати, главный документ в Дубае можно получить без компании и без зарплаты здесь. Рассказал тут:\nfortex-uae.com/virtual-work/"]


def boost():
    """@ronin.dubai: если свежий пост за первые часы набрал 300+ просмотров, оставляем под ним свой комментарий со ссылкой
    на /virtual-work/. Не чаще 1 раза в день, один раз на пост. Закрепить ответ через API нельзя."""
    if ALEX:
        return
    bp = os.path.join(D, "boosted.json")
    boosted = json.load(open(bp)) if os.path.exists(bp) else {}
    today = datetime.now(DUBAI).date().isoformat()
    if any(v.get("date") == today for v in boosted.values() if isinstance(v, dict)):
        return
    for p in recent_posts(10):
        if not p.get("id") or p["id"] in boosted or not p.get("text"):
            continue
        ts = datetime.fromisoformat((p.get("timestamp") or "").replace("+0000", "+00:00"))
        if datetime.now(DUBAI) - ts > timedelta(hours=BOOST_HOURS):
            continue
        if "ВИЗА" in p["text"] or "fortex-uae.com" in p["text"]:
            continue  # деловой пост уже с призывом
        try:
            r = call("GET", f"{p['id']}/insights", metric="views")
            views = (r.get("data") or [{}])[0].get("values", [{}])[0].get("value", 0)
        except Exception as e:
            print("boost insights", e)
            continue
        if views < BOOST_VIEWS:
            continue
        import random as _rb, re as _rr
        txt = llm(BOOST_PROMPT.format(post=p["text"][:400])) or _rb.choice(BOOST_FALLBACK)
        txt = _rr.sub(r"\s*[—–]\s*", ", ", txt).strip().strip("«»\"")
        txt = _rr.sub(r'[«»"„“”]', "", txt)
        if "fortex-uae.com/virtual-work" not in txt:
            txt = txt.rstrip() + "\nfortex-uae.com/virtual-work/"
        try:
            cont = call("POST", "me/threads", media_type="TEXT", text=txt[:480], reply_to_id=p["id"])
            time.sleep(3)
            rr = call("POST", "me/threads_publish", creation_id=cont["id"])
            boosted[p["id"]] = {"date": today, "views": views, "reply_id": rr.get("id"), "text": txt, "post": p.get("permalink", "")}
            print("boosted", p["id"], views, txt)
        except Exception as e:
            boosted[p["id"]] = {"error": str(e)[:200]}
            print("boost error", e)
        json.dump(boosted, open(bp, "w"), ensure_ascii=False, indent=1)
        return


def insights():
    """Статистика: просмотры, лайки, ответы, репосты по каждому посту за 14 дней и по аккаунту. threads/stats/latest.json и <дата>.json."""
    st = json.load(open(os.path.join(D, "status.json"))) if os.path.exists(os.path.join(D, "status.json")) else {}
    srcs = {os.path.basename(f)[:-5]: json.load(open(f, encoding="utf-8")) for f in glob.glob(os.path.join(D, "src", "*.json"))}
    out = {"generated": datetime.now(DUBAI).isoformat(timespec="minutes"), "posts": [], "errors": []}
    for slug, info in st.items():
        if not info.get("id") or datetime.now(DUBAI) - datetime.fromisoformat(info["at"]) > timedelta(days=14):
            continue
        row = {"slug": slug, "at": info["at"], "url": info.get("url"), "kind": srcs.get(slug, {}).get("kind"), "text": srcs.get(slug, {}).get("text", "")[:120]}
        try:
            r = call("GET", f"{info['id']}/insights", metric="views,likes,replies,reposts,quotes,shares")
            for m in r.get("data", []):
                row[m["name"]] = (m.get("values") or [{}])[0].get("value", m.get("total_value", {}).get("value"))
        except Exception as e:
            out["errors"].append(f"{slug}: {str(e)[:200]}")
        out["posts"].append(row)
    now = int(time.time())
    for label, days in (("account_1d", 1), ("account_7d", 7)):
        try:
            r = call("GET", "me/threads_insights", metric="views,likes,replies,reposts,quotes,followers_count", since=now - days * 86400, until=now)
            acc = {}
            for m in r.get("data", []):
                if "total_value" in m:
                    acc[m["name"]] = m["total_value"].get("value")
                else:
                    acc[m["name"]] = sum(v.get("value", 0) for v in m.get("values", []))
            out[label] = acc
        except Exception as e:
            out["errors"].append(f"{label}: {str(e)[:200]}")
    # просмотры страницы (профиля) по дням за 7 дней и клики по ссылкам в шапке
    try:
        r = call("GET", "me/threads_insights", metric="views", since=now - 7 * 86400, until=now)
        for m in r.get("data", []):
            # 08.11: это ПРОСМОТРЫ постов по дням, а не заходы в профиль (заходов API не даёт, их видно только в приложении)
            out["views_by_day"] = [{"date": v.get("end_time", "")[:10], "views": v.get("value")} for v in m.get("values", [])]
    except Exception as e:
        out["errors"].append(f"views_by_day: {str(e)[:200]}")
    try:
        r = call("GET", "me/threads_insights", metric="clicks", since=now - 7 * 86400, until=now)
        out["link_clicks_7d"] = r.get("data", [])
    except Exception as e:
        out["errors"].append(f"clicks: {str(e)[:200]}")
    # подписчики по дням: снимок общего числа, прирост за сутки (API не даёт подписки по каждому посту)
    fp = os.path.join(D, "stats", "followers.json")
    os.makedirs(os.path.join(D, "stats"), exist_ok=True)
    fol = json.load(open(fp)) if os.path.exists(fp) else {}
    total = (out.get("account_1d") or {}).get("followers_count")
    today = datetime.now(DUBAI).date().isoformat()
    if total is not None:
        fol[today] = total
        json.dump(dict(sorted(fol.items())[-120:]), open(fp, "w"), indent=1)
    days = sorted(fol)
    if len(days) >= 2:
        out["followers_gain_1d"] = fol[days[-1]] - fol[days[-2]]
    if len(days) >= 8:
        out["followers_gain_7d"] = fol[days[-1]] - fol[days[-8]]
    pv = {x["date"]: x["views"] for x in out.get("views_by_day", [])}
    out["views_1d"] = pv.get(max(pv)) if pv else None
    out["link_clicks_7d_total"] = sum(v.get("value", 0) for m in out.get("link_clicks_7d", []) for v in m.get("link_total_values", []))
    # качество поста: не просмотры, а действия (ответы, репосты, цитаты, пересылки) на 1000 просмотров
    for p in out["posts"]:
        act = sum(p.get(k) or 0 for k in ("replies", "reposts", "quotes", "shares"))
        p["actions"] = act
        p["actions_per_1k"] = round(act * 1000 / p["views"], 1) if p.get("views") else None
    kinds = {}
    for p in out["posts"]:
        k = p.get("kind") or "—"
        kinds.setdefault(k, {"posts": 0, "views": 0, "replies": 0, "likes": 0})
        kinds[k]["posts"] += 1
        for m in ("views", "replies", "likes"):
            kinds[k][m] += p.get(m) or 0
    out["by_kind"] = {k: {**v, "avg_views": round(v["views"] / v["posts"], 1), "avg_replies": round(v["replies"] / v["posts"], 2)} for k, v in kinds.items()}
    os.makedirs(os.path.join(D, "stats"), exist_ok=True)
    for name in ("latest.json", datetime.now(DUBAI).date().isoformat() + ".json"):
        json.dump(out, open(os.path.join(D, "stats", name), "w"), ensure_ascii=False, indent=1)
    print("insights", len(out["posts"]), "posts, errors:", out["errors"][:3])


def check():
    me = call("GET", "me", fields="id,username,threads_profile_picture_url")
    json.dump({"username": me.get("username"), "id": me.get("id"), "checked": datetime.now(DUBAI).isoformat(timespec="minutes")},
              open(os.path.join(D, "me.json"), "w"), ensure_ascii=False, indent=1)
    print("token ok:", me.get("username"))


def history():
    """Последние 60 постов аккаунта (включая написанные вручную) со статистикой → stats/history.json. Для анализа, что заходит."""
    rows, url_params = [], {"fields": "id,text,timestamp,permalink,media_type,topic_tag", "limit": 50}
    data = call("GET", "me/threads", **url_params)
    posts = data.get("data", [])
    after = data.get("paging", {}).get("cursors", {}).get("after")
    if after and len(posts) < 60:
        try:
            posts += call("GET", "me/threads", after=after, **url_params).get("data", [])
        except Exception as e:
            print("page2:", e)
    for p in posts[:60]:
        row = {k: p.get(k) for k in ("id", "timestamp", "permalink", "media_type", "topic_tag")}
        row["text"] = (p.get("text") or "")[:500]
        row["len"] = len(p.get("text") or "")
        try:
            r = call("GET", f"{p['id']}/insights", metric="views,likes,replies,reposts,quotes,shares")
            for m in r.get("data", []):
                row[m["name"]] = (m.get("values") or [{}])[0].get("value", m.get("total_value", {}).get("value"))
        except Exception as e:
            row["error"] = str(e)[:150]
        rows.append(row)
    os.makedirs(os.path.join(D, "stats"), exist_ok=True)
    json.dump({"generated": datetime.now(DUBAI).isoformat(timespec="minutes"), "posts": rows},
              open(os.path.join(D, "stats", "history.json"), "w"), ensure_ascii=False, indent=1)
    print("history", len(rows))


def refresh():
    r = urllib.request.urlopen(f"https://graph.threads.net/refresh_access_token?grant_type=th_refresh_token&access_token={TOKEN}", timeout=60)
    print("refreshed, expires_in", json.loads(r.read()).get("expires_in"))


def demographics():
    """Аудитория аккаунта: возраст, пол, страны, города подписчиков (Threads API follower_demographics, от 100 подписчиков)."""
    out = {"generated": datetime.now(DUBAI).isoformat(timespec="minutes")}
    for b in ("age", "gender", "country", "city"):
        try:
            r = call("GET", "me/threads_insights", metric="follower_demographics", breakdown=b)
            out[b] = r.get("data", [])
        except Exception as e:
            out[b] = {"error": str(e)[:300]}
    os.makedirs(os.path.join(D, "stats"), exist_ok=True)
    json.dump(out, open(os.path.join(D, "stats", "demographics.json"), "w"), ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False)[:2000])


if __name__ == "__main__":
    if not TOKEN:
        print("no THREADS_TOKEN, skip")
        sys.exit(0)
    {"publish": publish, "dedupe": dedupe, "search": search, "refresh": refresh, "check": check, "probe": probe, "replies": replies, "insights": insights, "history": history, "demographics": demographics}[sys.argv[1]]()
