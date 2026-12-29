"""أدوات مشتركة: جلب الخلاصات، تنظيف النص، نداءات تيليجرام، وملف الحالة.

بايثون 3 قياسي فقط، بلا أي اعتماديات خارجية.
"""
from __future__ import annotations

import copy
import gzip
import hashlib
import html as html_mod
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

USER_AGENT = "TelegramNewsBot/1.0 (stdlib; +https://github.com)"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_PATH = os.environ.get("STATE_PATH") or os.path.join(ROOT, "state", "state.json")
CONFIG_PATH = os.environ.get("CONFIG_PATH") or os.path.join(ROOT, "config.json")
ISTANBUL = timezone(timedelta(hours=3))


class BotError(Exception):
    """خطأ مفهوم للمشغّل، برسالة عربية قابلة للقراءة."""


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- الإعدادات

def load_config(path=None):
    path = path or CONFIG_PATH
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except FileNotFoundError:
        raise BotError("ملف الإعداد غير موجود: %s" % path)
    except json.JSONDecodeError as exc:
        raise BotError("ملف الإعداد فيه خطأ صياغة JSON: %s" % exc)
    if not isinstance(cfg.get("sources"), list) or not cfg["sources"]:
        raise BotError("قائمة المصادر في config.json فارغة")
    return cfg


# ---------------------------------------------------------------- الشبكة

def http_get(url, timeout=25):
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, "
                  "application/feed+json, application/json;q=0.8, text/xml;q=0.8, */*;q=0.5",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        encoding = (resp.headers.get("Content-Encoding") or "").lower()
        final_url = resp.geturl()
    if encoding == "gzip":
        try:
            raw = gzip.decompress(raw)
        except OSError:
            pass
    elif encoding == "deflate":
        try:
            raw = zlib.decompress(raw)
        except zlib.error:
            try:
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
            except zlib.error:
                pass
    return raw, final_url


# ---------------------------------------------------------------- تنظيف النص

_BLOCK_TAGS = {
    "p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6",
    "tr", "td", "th", "table", "section", "article", "header", "footer",
    "blockquote", "pre", "figure", "figcaption", "hr",
}
_SKIP_TAGS = {"script", "style", "noscript", "svg", "iframe"}


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS:
            if self._skip:
                self._skip -= 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def _collapse(text):
    text = text.replace("\u00a0", " ").replace("\r", "\n")
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"[ \t\f\v]+", " ", line).strip()
        if line:
            lines.append(line)
        elif lines and lines[-1] != "":
            lines.append("")
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines).strip()


def clean_html(text):
    """يحوّل HTML أو نصاً خاماً إلى نص عادي بأسطر نظيفة."""
    if not text:
        return ""
    text = str(text)
    if "<" not in text and "&" not in text:
        return _collapse(text)
    parser = _TextExtractor()
    try:
        parser.feed(text)
        parser.close()
        out = "".join(parser.parts)
    except Exception:
        out = re.sub(r"<[^>]+>", " ", text)
    return _collapse(html_mod.unescape(out))


_NAV_MARKS = re.compile(r"[|›»•·]")
_NAV_BLOCK = re.compile(r"(cookie|privacy policy|subscribe|newsletter|sign in|log in|contact sales|"
                        r"get started|terms of service|all rights reserved|skip to content)", re.I)


def _looks_like_nav(seg):
    """هل هذا المقطع قائمة تنقّل من موقع، وليس جملة؟

    قوائم المواقع تبدأ بعناوين بأحرف كبيرة بلا علامة نهاية جملة، مثل:
    "Contact sales Get started for free Application Modernization ...".
    """
    words = seg.split()
    if len(words) < 6:
        return False
    head = words[:15]
    caps = sum(1 for w in head if w[:1].isupper())
    if caps >= 6 and not re.search(r"[.!?؟]", " ".join(head)):
        return True
    return seg.count("&") >= 3


def strip_nav(text):
    """يرمي كتل التنقّل والقوائم من نص الصفحة، ويقف عند أول كتلة بعد محتوى."""
    kept = []
    for seg in _sentences(text):
        seg = seg.strip()
        if not seg:
            continue
        if _looks_like_nav(seg):
            if kept:
                break
            continue
        terminal = bool(re.search(r"[.!?؟]\s*$", seg))
        if not terminal:
            if len(seg.split()) < 6:
                continue  # عنوان قسم أو زر في قائمة تنقّل
            if "|" in seg or _NAV_BLOCK.search(seg):
                continue  # صف تنقّل أو نص دعائي متكرر
            if len(seg) < 25:
                continue
        kept.append(seg)
    return " ".join(kept)


def trim_summary(text, limit=700):
    """يأخذ جملاً كاملة حتى الحد، بدل قطع الجملة في منتصفها."""
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    out = ""
    for seg in _sentences(text):
        candidate = (out + " " + seg).strip() if out else seg
        if len(candidate) > limit:
            break
        out = candidate
    return out or text[:limit]


def _sentences(text):
    text = _collapse(text)
    out = []
    for block in re.split(r"\n+", text):
        block = block.strip()
        if not block:
            continue
        for part in re.split(r"(?<=[.!?؟。])\s+(?=[A-Z0-9\"'“«(])", block):
            part = part.strip()
            if part:
                out.append(part)
    return out


_JUNK_SENTENCE = re.compile(
    r"^(read more|read the full|learn more|the post .* appeared first|continue reading|"
    r"subscribe|share this|click here|image|photo|credit:?)\b",
    re.I,
)


def _usable(sentence):
    if len(sentence) < 25:
        return False
    if _JUNK_SENTENCE.match(sentence):
        return False
    return True


def _wrap(line, width=110):
    words = line.split()
    out, cur = [], ""
    for word in words:
        if not cur:
            cur = word
        elif len(cur) + 1 + len(word) <= width:
            cur += " " + word
        else:
            out.append(cur)
            cur = word
    if cur:
        out.append(cur)
    return out


def build_summary_lines(text, cfg):
    """يبني ملخصاً من ٣ إلى ٥ أسطر من نص المصدر نفسه، بلا إضافة أي معلومة."""
    min_lines = int(cfg.get("summary_min_lines", 3))
    max_lines = int(cfg.get("summary_max_lines", 5))
    max_chars = int(cfg.get("summary_max_chars", 700))
    sentences = [s for s in _sentences(text) if _usable(s)]
    if not sentences:
        sentences = [s for s in _sentences(text) if s]
    lines, used = [], 0
    for sentence in sentences:
        if len(lines) >= max_lines or used >= max_chars:
            break
        room = max_chars - used
        if len(sentence) > room:
            sentence = sentence[: max(0, room - 1)].rstrip(" ,;:-") + "…"
        for piece in _wrap(sentence):
            if len(lines) >= max_lines:
                break
            lines.append(piece)
            used += len(piece)
        if used >= max_chars:
            break
    if len(lines) < min_lines and lines:
        merged = " ".join(lines)
        wrapped = _wrap(merged, width=90)
        lines = wrapped[:max_lines]
    terminal = (".", "!", "?", "؟", "。", "…", '"', ")", "”")
    if lines and not lines[-1].rstrip().endswith(terminal):
        if len(lines) > 1 and lines[-2].rstrip().endswith(terminal):
            lines.pop()
        else:
            lines[-1] = lines[-1].rstrip(" ,;:-—–") + "…"
    return lines


# ---------------------------------------------------------------- قراءة الخلاصات

def _local(tag):
    return tag.split("}")[-1].lower() if isinstance(tag, str) else ""


def parse_date(value):
    if not value:
        return None
    value = str(value).strip()
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
        if dt is not None:
            return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, IndexError):
        pass
    cleaned = value.replace("Z", "+00:00")
    for candidate in (cleaned, cleaned[:19]):
        try:
            dt = datetime.fromisoformat(candidate)
            return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d %b %Y %H:%M:%S"):
        try:
            return datetime.strptime(value[: len(fmt) + 4], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def item_key(link_or_title):
    return hashlib.sha1(link_or_title.strip().lower().encode("utf-8")).hexdigest()[:14]


def _parse_json_feed(text, source):
    data = json.loads(text)
    items = []
    for raw in data.get("items", []) or []:
        title = clean_html(raw.get("title") or "")
        link = (raw.get("url") or raw.get("external_url") or raw.get("id") or "").strip()
        body = clean_html(raw.get("content_text") or raw.get("content_html") or raw.get("summary") or "")
        items.append({
            "title": title,
            "link": link,
            "summary": body,
            "published": parse_date(raw.get("date_published") or raw.get("date_modified")),
            "source": source.get("name", ""),
            "source_url": source.get("url", ""),
            "weight": int(source.get("weight", 1)),
            "hashtags": list(source.get("hashtags") or []),
        })
    return items


def parse_feed(data, source):
    text = data.decode("utf-8", "replace").strip()
    if not text:
        raise BotError("خلاصة فارغة")
    if text[0] in "{[":
        return _parse_json_feed(text, source)
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        root = ET.fromstring(text.encode("utf-8"))

    items = []
    for node in root.iter():
        if _local(node.tag) not in ("item", "entry"):
            continue
        fields = {}
        for child in list(node):
            name = _local(child.tag)
            if name == "link":
                href = (child.get("href") or "").strip()
                rel = (child.get("rel") or "alternate").lower()
                if href and rel == "alternate" and not fields.get("link"):
                    fields["link"] = href
                elif child.text and child.text.strip() and not fields.get("link"):
                    fields["link"] = child.text.strip()
            elif name in ("title", "description", "summary", "content", "encoded", "id", "guid",
                          "pubdate", "published", "updated", "date", "name"):
                value = child.text or ""
                if name in ("content", "encoded"):
                    if len(value) > len(fields.get("content", "")):
                        fields["content"] = value
                elif name in ("description", "summary"):
                    if len(value) > len(fields.get("summary", "")):
                        fields["summary"] = value
                elif name in ("pubdate", "published", "updated", "date"):
                    if not fields.get("published"):
                        fields["published"] = value
                elif name in ("link", "id", "guid", "title"):
                    if not fields.get(name):
                        fields[name] = value
        title = clean_html(fields.get("title", "")).replace("\n", " ").strip()
        link = (fields.get("link") or fields.get("guid") or fields.get("id") or "").strip()
        body = clean_html(fields.get("content") or fields.get("summary") or "")
        if title and body.lower().startswith(title.lower()[:40].lower()):
            body = body[len(title):].lstrip(" :–—-")
        items.append({
            "title": title,
            "link": link,
            "summary": body,
            "published": parse_date(fields.get("published")),
            "source": source.get("name", ""),
            "source_url": source.get("url", ""),
            "weight": int(source.get("weight", 1)),
            "hashtags": list(source.get("hashtags") or []),
        })
    return items


def enrich_item(item, timeout=20):
    """يحسّن الملخص من صفحة الخبر نفسها إذا كان ملخص الخلاصة قصيراً."""
    if not item.get("link") or item.get("summary") and len(item["summary"]) > 320:
        return item
    try:
        raw, _ = http_get(item["link"], timeout=timeout)
    except Exception:
        return item
    page = raw.decode("utf-8", "replace")
    description = ""
    match = re.search(
        r'<meta[^>]+(?:property|name)=["\'](?:og:description|twitter:description|description)["\'][^>]*>',
        page, re.I)
    if match:
        tag = match.group(0)
        content = re.search(r'content=["\'](.*?)["\']', tag, re.S | re.I)
        if content:
            description = clean_html(content.group(1))
    paragraphs = []
    for match in re.finditer(r"<p[^>]*>(.*?)</p>", page, re.S | re.I):
        text = clean_html(match.group(1))
        if len(text) > 80 and not _JUNK_SENTENCE.match(text):
            paragraphs.append(text)
        if len(paragraphs) >= 3:
            break
    combined = "\n".join([description] + paragraphs).strip()
    if len(combined) > len(item.get("summary", "")):
        item["summary"] = combined
    return item


def fetch_source(source, max_items=25, timeout=25):
    data, _ = http_get(source["url"], timeout=timeout)
    items = parse_feed(data, source)
    items = [i for i in items if i.get("title") and i.get("link")]
    items.sort(key=lambda i: i.get("published") or datetime(1970, 1, 1, tzinfo=timezone.utc), reverse=True)
    return items[:max_items]


# ---------------------------------------------------------------- الاختيار والصياغة

def score_item(item, cfg, now=None):
    now = now or datetime.now(timezone.utc)
    score = int(item.get("weight", 1)) * 10
    haystack = (item.get("title", "") + " " + item.get("summary", "")[:600]).lower()
    for word in cfg.get("priority_keywords", []):
        if word.lower() in haystack:
            score += 12
    published = item.get("published")
    if published:
        hours = max(0.0, (now - published).total_seconds() / 3600.0)
        score += max(0, int(24 - min(hours, 24)))
    else:
        score -= 5
    return score


def pick_hashtags(item, cfg):
    tags = []
    for tag in list(cfg.get("hashtags") or []) + list(item.get("hashtags") or []):
        tag = tag.strip()
        if tag and tag not in tags:
            tags.append(tag)
    return tags[: int(cfg.get("hashtags_max", 6))]


# ---------------------------------------------------------------- الترجمة (Groq)

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

TRANSLATION_PROMPT = (
    "أنت محرر أخبار تقنية. ترجم العنوان والمقتطف إلى العربية الفصحى بأسلوب إخباري واضح ومباشر، "
    "بلا مبالغة وبلا حشو. أبقِ أسماء الشركات والمنتجات والأرقام كما هي، ويمكن كتابتها بالحروف اللاتينية. "
    "لا تترجم الرابط ولا تضفه. أعد JSON فقط بهذا الشكل بلا أي شرح: "
    '{"title": "...", "summary": "..."}'
)


def groq_api_key():
    value = os.environ.get("GROQ_API_KEY", "").strip()
    if not value:
        raise BotError("المتغير GROQ_API_KEY غير موجود في البيئة")
    return value


def _http_error_detail(exc, limit=180):
    """رسالة الخطأ من الخدمة، مقصوصة ومنزوعة أي توكن، للتشخيص فقط."""
    try:
        raw = exc.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return "بلا تفاصيل"
    raw = re.sub(r"(sk-|gsk_)[A-Za-z0-9_\-]+", "***", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    return raw[:limit] or "بلا تفاصيل"


def _groq_post(body, headers, timeout):
    """ينادي Groq. إذا رفض الموديل response_format يعيد المحاولة بدونه."""
    def call(payload):
        req = urllib.request.Request(
            GROQ_URL,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))

    try:
        return call(body)
    except urllib.error.HTTPError as exc:
        detail = _http_error_detail(exc)
        if exc.code in (400, 404, 422) and "response_format" in body:
            alt = dict(body)
            alt.pop("response_format", None)
            try:
                return call(alt)
            except urllib.error.HTTPError as exc2:
                raise BotError("Groq رفض الطلب (HTTP %s): %s" % (exc2.code, _http_error_detail(exc2)))
            except Exception as exc2:
                raise BotError("تعذر الوصول إلى Groq (%s)" % type(exc2).__name__)
        raise BotError("Groq رفض الطلب (HTTP %s): %s" % (exc.code, detail))
    except Exception as exc:
        raise BotError("تعذر الوصول إلى Groq (%s)" % type(exc).__name__)


def _parse_json_reply(content):
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except ValueError:
        match = re.search(r"\{.*\}", text, re.S)
        if match:
            try:
                return json.loads(match.group(0))
            except ValueError:
                pass
    raise BotError("رد Groq ليس JSON صالحاً")


MYMEMORY_URL = "https://api.mymemory.translated.net/get"
MYMEMORY_MAX_BYTES = 450  # الحد عند الخدمة 500 بايت للطلب الواحد


def _has_arabic(text):
    return any("\u0600" <= ch <= "\u06ff" for ch in str(text or ""))


def _mm_chunks(text, limit=MYMEMORY_MAX_BYTES):
    """يقسّم النص إلى قطع لا تتجاوز حد البايتات، ويفضّل نهايات الجمل."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    chunks, current = [], ""
    for piece in re.split(r"(?<=[.!?])\s+", text):
        candidate = (current + " " + piece).strip() if current else piece
        if len(candidate.encode("utf-8")) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        while len(piece.encode("utf-8")) > limit:
            cut = limit
            while cut > 0 and len(piece[:cut].encode("utf-8")) > limit:
                cut -= 1
            chunks.append(piece[:cut].strip())
            piece = piece[cut:].strip()
        current = piece
    if current:
        chunks.append(current)
    return [c for c in chunks if c]


def _mm_request(text, timeout):
    params = urllib.parse.urlencode({"q": text, "langpair": "en|ar"})
    req = urllib.request.Request(MYMEMORY_URL + "?" + params, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _mm_translate(text, timeout):
    """ترجمة قطعة واحدة عبر MyMemory، مع إعادة محاولة واحدة عند 429/5xx."""
    last_error = None
    for attempt in (1, 2):
        try:
            data = _mm_request(text, timeout)
        except urllib.error.HTTPError as exc:
            last_error = "HTTP %s" % exc.code
            if exc.code in (429, 500, 502, 503, 504) and attempt == 1:
                time.sleep(3)
                continue
            raise BotError("MyMemory رفض الطلب (%s)" % last_error)
        except Exception as exc:  # noqa: BLE001
            last_error = type(exc).__name__
            if attempt == 1:
                time.sleep(3)
                continue
            raise BotError("تعذر الوصول إلى MyMemory (%s)" % last_error)

        status = data.get("responseStatus")
        details = str(data.get("responseDetails") or "")
        if data.get("quotaFinished") or (status and int(status) != 200):
            if "MYMEMORY WARNING" in details.upper() or data.get("quotaFinished"):
                raise BotError("انتهت حصة MyMemory المجانية لهذا اليوم")
            raise BotError("MyMemory ردّ بخطأ (%s)" % (status or "؟"))
        out = html_mod.unescape(str((data.get("responseData") or {}).get("translatedText") or "")).strip()
        if not out:
            raise BotError("MyMemory رجع ترجمة فارغة")
        if not _has_arabic(out):
            raise BotError("MyMemory رجع نصاً بلا عربية")
        return out
    raise BotError("تعذر الوصول إلى MyMemory (%s)" % last_error)


def _translate_mymemory(title, summary, timeout):
    """ترجمة احتياطية بلا مفتاح. يعيد (العنوان، الملخص، عدد الأحرف)."""
    title_out = _mm_translate(title, timeout) if title else ""
    summary_out = ""
    if summary:
        parts = []
        for chunk in _mm_chunks(summary):
            parts.append(_mm_translate(chunk, timeout))
        summary_out = " ".join(parts).strip()
    if not title_out and not summary_out:
        raise BotError("لا يوجد نص لترجمته")
    used = len(title) + len(summary)
    return title_out, summary_out, used


GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent"
GEMINI_DEFAULT_MODEL = "gemini-helium"


def gemini_api_key():
    value = os.environ.get("GEMINI_API_KEY", "").strip()
    if not value:
        raise BotError("المتغير GEMINI_API_KEY غير موجود في البيئة")
    return value


def _translate_gemini(title, summary, settings):
    """الترجمة عبر Gemini API (generateContent). يعيد (العنوان، الملخص)."""
    model = settings.get("gemini_model") or GEMINI_DEFAULT_MODEL
    timeout = int(settings.get("timeout_seconds") or 25)
    max_chars = int(settings.get("max_chars") or 3000)
    body = {
        "systemInstruction": {"parts": [{"text": TRANSLATION_PROMPT}]},
        "contents": [{
            "role": "user",
            "parts": [{"text": json.dumps(
                {"title": title, "summary": summary[:max_chars]}, ensure_ascii=False)}],
        }],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 2048,
            "responseMimeType": "application/json",
        },
    }
    req = urllib.request.Request(
        GEMINI_URL % urllib.parse.quote(model),
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "x-goog-api-key": gemini_api_key(),
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        raise BotError("Gemini رفض الطلب (HTTP %s)" % exc.code)
    except Exception as exc:  # noqa: BLE001
        raise BotError("تعذر الوصول إلى Gemini (%s)" % type(exc).__name__)

    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts)
    except (KeyError, IndexError, TypeError):
        raise BotError("رد Gemini غير مفهوم")
    parsed = _parse_json_reply(text)
    new_title = (parsed.get("title") or "").strip()
    new_summary = (parsed.get("summary") or "").strip()
    if not new_title:
        raise BotError("ترجمة Gemini رجعت فارغة")
    return new_title, new_summary


def _translate_groq(title, summary, settings):
    """الترجمة عبر Groq. يعيد (العنوان، الملخص)."""
    model = settings.get("model") or "openai/gpt-oss-120b"
    timeout = int(settings.get("timeout_seconds") or 25)
    max_chars = int(settings.get("max_chars") or 3000)
    body = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": 3000,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": TRANSLATION_PROMPT},
            {
                "role": "user",
                "content": json.dumps({"title": title, "summary": summary[:max_chars]}, ensure_ascii=False),
            },
        ],
    }
    headers = {
        "Authorization": "Bearer " + groq_api_key(),
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    result = _groq_post(body, headers, timeout)
    try:
        content = result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise BotError("رد Groq غير مفهوم")
    data = _parse_json_reply(content)
    new_title = (data.get("title") or "").strip()
    new_summary = (data.get("summary") or "").strip()
    if not new_title:
        raise BotError("ترجمة العنوان رجعت فارغة")
    return new_title, new_summary


def translate_item(item, cfg):
    """يترجم عنوان الخبر ومقتطفه إلى العربية.

    السلسلة: Groq إن وُجد مفتاحه، ثم MyMemory المجانية بلا مفتاح، ثم خطأ
    (فيتولى المنادي إرسال النص الأصلي مع سطر التنبيه).
    """
    settings = cfg.get("translation") or {}
    timeout = int(settings.get("timeout_seconds") or 25)

    title = re.sub(r"\s+", " ", item.get("title", "")).strip()
    summary = re.sub(r"\s+", " ", item.get("summary", "")).strip()
    if not title and not summary:
        raise BotError("لا يوجد نص لترجمته")

    problems = []
    new_title = new_summary = ""
    provider = ""
    chars = 0

    if os.environ.get("GEMINI_API_KEY", "").strip():
        try:
            new_title, new_summary = _translate_gemini(title, summary, settings)
            provider = "gemini"
            chars = len(title) + len(summary)
        except BotError as exc:
            problems.append("Gemini: %s" % exc)
    else:
        problems.append("Gemini: لا يوجد مفتاح")

    if not provider and os.environ.get("GROQ_API_KEY", "").strip():
        try:
            new_title, new_summary = _translate_groq(title, summary, settings)
            provider = "groq"
            chars = len(title) + len(summary)
        except BotError as exc:
            problems.append("Groq: %s" % exc)
    elif not provider:
        problems.append("Groq: لا يوجد مفتاح")

    if not provider:
        try:
            new_title, new_summary, chars = _translate_mymemory(title, summary, timeout)
            provider = "mymemory"
        except BotError as exc:
            problems.append("MyMemory: %s" % exc)
            raise BotError(" | ".join(problems))

    if not new_title:
        raise BotError("ترجمة العنوان رجعت فارغة")
    if problems:
        log("تنبيه: %s" % " | ".join(problems))
    log("الترجمة عبر %s (%d حرفاً)." % (provider, chars))

    item["title_source"] = title
    item["summary_source"] = summary
    item["title"] = new_title
    if new_summary:
        item["summary"] = new_summary
    item["translated"] = True
    item["translation_provider"] = provider
    item["translation_chars"] = chars
    return item


def format_post(item, cfg, translated=True):
    greeting = cfg.get("greeting") or "السلام عليكم ورحمة الله وبركاته، حياكم الله جميعاً"
    welcome = (cfg.get("welcome_line") or "").replace("{channel_name}", cfg.get("channel_name", ""))
    title = re.sub(r"\s+", " ", item.get("title", "")).strip()
    lines = build_summary_lines(item.get("summary", ""), cfg)
    tags = pick_hashtags(item, cfg)

    parts = [greeting]
    if welcome:
        parts.append(welcome)
    parts.append("")
    parts.append("📰 " + title)
    if not translated:
        parts.append("⚠️ (بلا ترجمة — النص بلغة المصدر)")
    if lines:
        parts.append("")
        parts.extend(lines)
    parts.append("")
    parts.append("🔗 " + item.get("link", ""))
    if tags:
        parts.append("")
        parts.append(" ".join(tags))
    return "\n".join(parts).strip()


def draft_keyboard(key):
    return {"inline_keyboard": [[
        {"text": "✅ نشر", "callback_data": "p:" + key},
        {"text": "🗑 تجاهل", "callback_data": "i:" + key},
    ]]}


# ---------------------------------------------------------------- تيليجرام

def _sanitize(text, token):
    text = str(text)
    if token:
        text = text.replace(token, "***")
    return text


def telegram(method, payload=None, timeout=30, token=None):
    token = token or os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise BotError("المتغير TELEGRAM_BOT_TOKEN غير موجود في البيئة")
    url = "https://api.telegram.org/bot%s/%s" % (token, method)
    body = json.dumps(payload or {}).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise BotError("تيليجرام رفض %s: %s" % (method, _sanitize(detail, token)))
    except Exception as exc:  # noqa: BLE001 - نريد رسالة نظيفة فقط
        raise BotError("تعذر الاتصال بتيليجرام (%s): %s" % (method, _sanitize(exc, token)))
    if not data.get("ok"):
        raise BotError("تيليجرام رفض %s: %s" % (method, _sanitize(json.dumps(data, ensure_ascii=False), token)))
    return data.get("result")


def owner_chat_id():
    value = os.environ.get("OWNER_CHAT_ID", "").strip()
    if not value:
        raise BotError("المتغير OWNER_CHAT_ID غير موجود في البيئة")
    return value


def channel_id():
    value = os.environ.get("CHANNEL_ID", "").strip()
    if not value:
        raise BotError("المتغير CHANNEL_ID غير موجود في البيئة")
    return value


# ---------------------------------------------------------------- الحالة

def new_state():
    return {
        "version": 1,
        "mode": "manual",
        "offset": 0,
        "items": {},
        "drafts": {},
        "last_draft_run": None,
        "last_publish_run": None,
    }


def get_mode(state):
    mode = str(state.get("mode") or "manual").lower()
    return mode if mode in ("auto", "manual") else "manual"


def load_state(path=None):
    path = path or STATE_PATH
    try:
        with open(path, encoding="utf-8") as fh:
            state = json.load(fh)
    except FileNotFoundError:
        return new_state()
    except json.JSONDecodeError:
        log("تنبيه: ملف الحالة تالف، سيبدأ من حالة جديدة.")
        return new_state()
    base = new_state()
    base.update(state)
    base.setdefault("items", {})
    base.setdefault("drafts", {})
    return base


def save_state(state, path=None):
    path = path or STATE_PATH
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".state-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


# ------------------------------------------------ الحالة في المستودع (دمج آمن)

def in_actions():
    """هل نعمل داخل GitHub Actions؟"""
    return os.environ.get("GITHUB_ACTIONS") == "true"


def _branch():
    return os.environ.get("GITHUB_REF_NAME") or "main"


def _git(args, timeout=90):
    """ينفّذ أمر git. لا يطبع أي مخرجات قد تحوي أسراراً."""
    try:
        proc = subprocess.run(["git"] + args, cwd=ROOT, capture_output=True,
                              text=True, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    return proc.returncode == 0, out


def _sync_from_remote():
    """يجيب أحدث نسخة من الفرع. في Actions فقط، ويُرجع False عند الفشل."""
    if not in_actions():
        return True
    ok, out = _git(["fetch", "--quiet", "origin", _branch()])
    if not ok:
        log("تنبيه: تعذر جلب أحدث حالة من الفرع (%s)." % out[:200])
        return False
    ok, out = _git(["reset", "--hard", "--quiet", "FETCH_HEAD"])
    if not ok:
        log("تنبيه: تعذر تحديث نسخة العمل (%s)." % out[:200])
        return False
    return True


def _commit_and_push(path):
    rel = os.path.relpath(path, ROOT)
    _git(["config", "user.name", "news-bot"])
    _git(["config", "user.email", "actions@users.noreply.github.com"])
    ok, _ = _git(["add", rel])
    if not ok:
        return False
    ok, _ = _git(["diff", "--cached", "--quiet"])
    if ok:
        return True  # لا شيء جديد
    ok, out = _git(["commit", "--quiet", "-m",
                    "chore(state): تحديث حالة النشر [skip ci]"])
    if not ok:
        log("تنبيه: تعذر تثبيت الحالة (%s)." % out[:200])
        return False
    ok, out = _git(["push", "--quiet", "origin", "HEAD:%s" % _branch()])
    if not ok:
        log("تنبيه: تعذر دفع الحالة إلى الفرع (%s)." % out[:200])
    return ok


def _state_diff(base, cur):
    """ما الذي غيّرته هذه العملية مقارنة بالنسخة التي بدأت منها؟"""
    base_items = base.get("items") or {}
    cur_items = cur.get("items") or {}
    base_drafts = base.get("drafts") or {}
    cur_drafts = cur.get("drafts") or {}
    base_queue = base.get("compose_queue") or {}
    cur_queue = cur.get("compose_queue") or {}
    items = {k for k, v in cur_items.items() if base_items.get(k) != v}
    drafts = {k for k, v in cur_drafts.items() if base_drafts.get(k) != v}
    queue = {k for k, v in cur_queue.items() if base_queue.get(k) != v}
    removed = set(base_drafts) - set(cur_drafts)
    fields = {k for k, v in cur.items()
              if not isinstance(v, dict) and base.get(k) != v}
    return items, drafts, queue, removed, fields


def _apply_diff(base, cur, items, drafts, queue, removed, fields):
    for key in items:
        value = (cur.get("items") or {}).get(key)
        if value is not None:
            base.setdefault("items", {})[key] = value
    for key in drafts:
        value = (cur.get("drafts") or {}).get(key)
        if value is not None:
            base.setdefault("drafts", {})[key] = value
    for key in queue:
        value = (cur.get("compose_queue") or {}).get(key)
        if value is not None:
            base.setdefault("compose_queue", {})[key] = value
    for key in removed:
        base.setdefault("drafts", {}).pop(key, None)
    for name in fields:
        if name in cur:
            base[name] = cur[name]
    return base


def save_state_merged(state, baseline, path=None, attempts=4):
    """يحفظ الحالة بعد دمج تغييرات هذه العملية في أحدث نسخة من الفرع.

    الغرض: لو اشتغلت عمليتان في نفس الوقت (مسودة وقراءة أزرار) لا يضيع سجل
    مسودة ولا يعود خبر منشور للظهور. يعيد النسخة المدمجة لتُستخدم أساساً
    للمقارنة في المرة القادمة.
    """
    path = path or STATE_PATH
    if not in_actions():
        save_state(state, path)
        return copy.deepcopy(state)

    items, drafts, queue, removed, fields = _state_diff(baseline, state)
    for attempt in range(1, attempts + 1):
        _sync_from_remote()
        fresh = load_state(path)
        merged = _apply_diff(fresh, state, items, drafts, queue, removed, fields)
        prune_state(merged)
        save_state(merged, path)
        if _commit_and_push(path):
            state.clear()
            state.update(merged)
            return copy.deepcopy(merged)
        log("تعارض عند حفظ الحالة، إعادة المحاولة (%d/%d)." % (attempt, attempts))
        time.sleep(3)
    raise BotError("تعذر حفظ الحالة في الفرع بعد %d محاولات" % attempts)


# ------------------------------------------------ GitHub API (بلا طباعة أي سر)

def github_api(path, method="GET", payload=None, timeout=25):
    """نداء GitHub API بهوية التشغيل. لا يُطبع التوكن في أي حال."""
    token = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    repo = (os.environ.get("GITHUB_REPOSITORY") or "").strip()
    if not token or not repo:
        return None
    url = "https://api.github.com/repos/%s/%s" % (repo, path.lstrip("/"))
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
        return json.loads(body) if body.strip() else {}
    except urllib.error.HTTPError as exc:
        log("تنبيه: GitHub API رفض الطلب (HTTP %s) على %s." % (exc.code, path))
        return None
    except Exception as exc:  # noqa: BLE001
        log("تنبيه: تعذر الوصول إلى GitHub API (%s)." % type(exc).__name__)
        return None


PENDING_STATES = ("pending", "queued", "waiting", "requested")


def _waiting_runs(workflow):
    """عدد تشغيلات سير معيّن المنتظرة في الطابور. None يعني تعذر الفحص."""
    data = github_api("actions/workflows/%s/runs?per_page=10" % workflow)
    if data is None:
        return None
    runs = data.get("workflow_runs") or []
    return sum(1 for r in runs if str(r.get("status") or "") in PENDING_STATES)


def draft_run_waiting():
    """هل يوجد تشغيل draft في الانتظار؟ publish ينهي جلسته ليسرع بدءه."""
    return bool(_waiting_runs("draft.yml"))


def queued_publish_runs():
    """عدد تشغيلات publish المنتظرة. None يعني تعذر الفحص."""
    return _waiting_runs("publish.yml")


def dispatch_publish(watch_minutes, chain_count):
    """يطلق التشغيل التالي في سلسلة publish."""
    data = github_api("actions/workflows/publish.yml/dispatches", method="POST", payload={
        "ref": _branch(),
        "inputs": {
            "watch_minutes": str(watch_minutes),
            "chain": "true",
            "chain_count": str(chain_count),
        },
    })
    return data is not None


def prune_state(state, days=45):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    for bucket in ("items", "drafts"):
        table = state.get(bucket) or {}
        for key in [k for k, v in table.items() if str(v.get("ts", "")) < cutoff and v.get("status") in (None, "published", "ignored")]:
            table.pop(key, None)


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def local_time(dt):
    if not dt:
        return ""
    return dt.astimezone(ISTANBUL).strftime("%Y-%m-%d %H:%M")


def fail(message, code=1):
    print("خطأ: " + message, file=sys.stderr, flush=True)
    sys.exit(code)


