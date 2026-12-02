"""Яндекс Вебмастер: сколько страниц сайта в поиске, показы и запросы. Токен: секрет METRIKA_TOKEN или WEBMASTER_TOKEN (OAuth).
Пишет stats/webmaster.json. Если у токена нет прав на Вебмастер, пишет туда ошибку."""
import json, os, urllib.request, datetime
TOKEN = os.environ.get("WEBMASTER_TOKEN") or os.environ.get("METRIKA_TOKEN", "")
API = "https://api.webmaster.yandex.net/v4"
OUT = "stats/webmaster.json"


def get(path):
    req = urllib.request.Request(API + path, headers={"Authorization": f"OAuth {TOKEN}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


res = {"generated": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%MZ")}
try:
    uid = get("/user")["user_id"]
    hosts = get(f"/user/{uid}/hosts")["hosts"]
    host = next((h for h in hosts if "fortex-uae.com" in h.get("ascii_host_url", "")), None)
    res["hosts"] = [h.get("ascii_host_url") for h in hosts]
    if not host:
        res["error"] = "сайт fortex-uae.com не добавлен в Вебмастер этого аккаунта"
    else:
        hid = host["host_id"]
        res["host"] = host
        res["summary"] = get(f"/user/{uid}/hosts/{hid}/summary")
        try:
            res["indexing_history"] = get(f"/user/{uid}/hosts/{hid}/indexing/history")
        except Exception as e:
            res["indexing_history_error"] = str(e)
        try:
            res["in_search_samples"] = get(f"/user/{uid}/hosts/{hid}/search-urls/in-search/samples?limit=100")
        except Exception as e:
            res["in_search_error"] = str(e)
        try:
            res["queries"] = get(f"/user/{uid}/hosts/{hid}/search-queries/popular?order_by=TOTAL_SHOWS&query_indicator=TOTAL_SHOWS&query_indicator=TOTAL_CLICKS&query_indicator=AVG_SHOW_POSITION&limit=50")
        except Exception as e:
            res["queries_error"] = str(e)
except urllib.error.HTTPError as e:
    res["error"] = f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:400]}"
except Exception as e:
    res["error"] = str(e)
os.makedirs("stats", exist_ok=True)
json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=1)
print(json.dumps(res, ensure_ascii=False)[:2000])
