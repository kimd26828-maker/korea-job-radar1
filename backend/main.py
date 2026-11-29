import os, re, time, hashlib
import xml.etree.ElementTree as ET
from datetime import datetime
import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="Korea Job Radar API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

WORKNET_KEY = os.getenv("WORKNET_KEY", "")
DEEPL_KEY = os.getenv("DEEPL_KEY", "")
KAKAO_KEY = os.getenv("KAKAO_KEY", "")
REGION_CODE = os.getenv("REGION_CODE", "41000")  # 41000 = Gyeonggi (check in Worknet docs)
WORKNET_URL = "https://openapi.work.go.kr/opi/opi/opia/wantedApi.do"

REGIONS = {"화성": "Хвасон", "수원": "Сувон", "서울": "Сеул", "인천": "Инчхон", "부산": "Пусан",
           "대구": "Тэгу", "대전": "Тэджон", "광주": "Кванджу", "울산": "Ульсан", "제주": "Чеджу", "경기": "Кёнгидо"}
PHONE = re.compile(r"\+?\d[\d\s-]{8,}\d")
cache, tcache, gcache = {}, {}, {}


def mask(t):
    return PHONE.sub("[телефон скрыт]", t or "")


def translate(text):
    if not DEEPL_KEY or not text:
        return text
    if text in tcache:
        return tcache[text]
    host = "api-free.deepl.com" if DEEPL_KEY.endswith(":fx") else "api.deepl.com"
    try:
        r = httpx.post(f"https://{host}/v2/translate", timeout=15,
                       headers={"Authorization": f"DeepL-Auth-Key {DEEPL_KEY}"},
                       data={"text": text, "target_lang": "RU"})
        out = r.json()["translations"][0]["text"]
    except Exception:
        return text
    tcache[text] = out
    return out


def geocode(addr):
    if not KAKAO_KEY or not addr:
        return None, None
    if addr in gcache:
        return gcache[addr]
    try:
        r = httpx.get("https://dapi.kakao.com/v2/local/search/address.json", timeout=10,
                      headers={"Authorization": f"KakaoAK {KAKAO_KEY}"}, params={"query": addr})
        d = r.json()["documents"][0]
        res = (float(d["y"]), float(d["x"]))
    except Exception:
        res = (None, None)
    gcache[addr] = res
    return res


def pay_of(sal_type, sal):
    nums = re.findall(r"\d[\d,]*", sal or "")
    pay = int(nums[0].replace(",", "")) if nums else 0
    unit = "час" if "시급" in (sal_type or "") else "день" if "일" in (sal_type or "") else "месяц"
    if unit == "месяц" and 0 < pay < 100000:  # annual salary in 10k KRW etc. -> leave as is
        pass
    return pay, unit


def region_of(addr):
    for k, v in REGIONS.items():
        if k in (addr or ""):
            return v
    return "Кёнгидо"


def fetch_worknet(keyword="", region=REGION_CODE, limit=100):
    if not WORKNET_KEY:
        return []
    key = (keyword, region, limit)
    if key in cache and time.time() - cache[key][0] < 1800:
        return cache[key][1]
    params = {"authKey": WORKNET_KEY, "callTp": "L", "returnType": "XML", "startPage": 1,
              "display": limit, "region": region}
    if keyword:
        params["keyword"] = keyword
    r = httpx.get(WORKNET_URL, params=params, timeout=30)
    root = ET.fromstring(r.content)
    jobs = []
    for w in root.iter("wanted"):
        g = lambda tag: (w.findtext(tag) or "").strip()
        addr = g("basicAddr") or g("region")
        pay, unit = pay_of(g("salTpNm"), g("sal"))
        try:
            age = (datetime.now() - datetime.strptime(g("regDt")[:10], "%Y-%m-%d")).days
        except Exception:
            age = 0
        lat, lng = geocode(addr)
        title = g("title")
        text = mask(f"{title}\n{g('company')}\n{g('sal')}\n{addr}\n{g('career')} {g('minEdubg')}\n{g('wantedInfoUrl')}")
        jobs.append({
            "id": int(hashlib.md5(g("wantedAuthNo").encode()).hexdigest()[:8], 16),
            "t": title, "c": g("company"), "r": region_of(addr), "d": addr, "tp": "Полная",
            "pay": pay, "u": unit, "l": "ko", "v": ["F-4"], "src": "Корейский сайт", "age": max(age, 0),
            "lat": lat, "lng": lng, "o": text, "ru": translate(text), "url": g("wantedInfoUrl"),
        })
    cache[key] = (time.time(), jobs)
    return jobs


@app.get("/")
def health():
    return {"ok": True, "worknet": bool(WORKNET_KEY), "deepl": bool(DEEPL_KEY), "kakao": bool(KAKAO_KEY)}


@app.get("/jobs")
def jobs(q: str = "", region: str = REGION_CODE, limit: int = 100):
    return fetch_worknet(q, region, min(limit, 100))
