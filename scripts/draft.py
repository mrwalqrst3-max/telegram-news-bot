#!/usr/bin/env python3
"""سير العمل الأول: يجيب الجديد من المصادر، يختار أهم خبر، ويكتب منشوراً بالفصحى.

السلوك يتبع الوضع المحفوظ في ملف الحالة:
- manual (الافتراضي): يرسل مسودة للمالك بزرّي «نشر» و«تجاهل»، ولا ينشر شيئاً.
- auto: ينشر على القناة فوراً ثم يرسل للمالك إشعاراً قصيراً.

الوضع يُبدَّل من الخاص بأمر /auto أو /manual، ويعرضه /status.
"""
from __future__ import annotations

import argparse
import copy
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import common  # noqa: E402


def collect(cfg, state, now):
    lookback = int(cfg.get("lookback_hours", 36))
    cutoff = now - timedelta(hours=lookback)
    max_items = int(cfg.get("max_items_per_feed", 25))
    seen = state.get("items") or {}

    def fetch(source):
        try:
            return source, common.fetch_source(source, max_items=max_items), None
        except Exception as exc:  # noqa: BLE001 - مصدر واحد معطل لا يوقف الباقي
            return source, [], str(exc)

    candidates, errors = [], []
    sources = cfg["sources"]
    with ThreadPoolExecutor(max_workers=min(6, len(sources))) as pool:
        for source, items, error in pool.map(fetch, sources):
            if error:
                errors.append((source.get("name", "?"), error))
                continue
            for item in items:
                key = common.item_key(item.get("link") or item.get("title", ""))
                if key in seen:
                    continue
                published = item.get("published")
                if published and published < cutoff:
                    continue
                item["key"] = key
                candidates.append(item)
    return candidates, errors


def record(state, item, post, status, message_id=None, channel_message_id=None):
    stamp = common.now_iso()
    state.setdefault("items", {})[item["key"]] = {
        "status": status,
        "ts": stamp,
        "title": item.get("title", "")[:200],
        "source": item.get("source", ""),
        "link": item.get("link", ""),
        "message_id": message_id,
        "channel_message_id": channel_message_id,
        "provider": item.get("translation_provider") or "",
        "chars": item.get("translation_chars") or 0,
    }
    if status != "published":
        state.setdefault("drafts", {})[item["key"]] = {
            "ts": stamp,
            "status": status,
            "text": post,
            "title": item.get("title", "")[:200],
            "source": item.get("source", ""),
            "link": item.get("link", ""),
            "message_id": message_id,
            "provider": item.get("translation_provider") or "",
            "chars": item.get("translation_chars") or 0,
        }


def publish_now(item, post, state, owner):
    """الوضع التلقائي: نشر مباشر على القناة + إشعار قصير للمالك."""
    result = common.telegram("sendMessage", {
        "chat_id": common.channel_id(),
        "text": post,
        "disable_web_page_preview": False,
    })
    record(state, item, post, "published", channel_message_id=result.get("message_id"))
    common.log("نُشر تلقائياً على القناة: %s" % item.get("title", "")[:80])
    try:
        common.telegram("sendMessage", {
            "chat_id": owner,
            "text": "✅ نُشر تلقائياً على القناة (الوضع التلقائي).\n\n📰 %s\n🔗 %s" % (
                item.get("title", ""), item.get("link", "")),
            "disable_web_page_preview": True,
        })
    except common.BotError as exc:
        common.log("تنبيه: نُشر على القناة لكن تعذر إشعار المالك: %s" % exc)


def main():
    parser = argparse.ArgumentParser(description="توليد المنشور: مسودة للمالك أو نشر تلقائي")
    parser.add_argument("--dry-run", action="store_true", help="اطبع المنشور فقط بدون إرسال أو تعديل للحالة")
    parser.add_argument("--config", default=None)
    parser.add_argument("--state", default=None)
    args = parser.parse_args()

    dry_run = args.dry_run or os.environ.get("DRY_RUN") == "1"
    cfg = common.load_config(args.config)
    state = common.load_state(args.state)
    baseline = copy.deepcopy(state)
    mode = common.get_mode(state)
    now = datetime.now(timezone.utc)
    common.log("الوضع الحالي: %s" % ("تلقائي" if mode == "auto" else "يدوي"))

    candidates, errors = collect(cfg, state, now)
    for name, error in errors:
        common.log("تحذير: تعذر جلب %s (%s)" % (name, error))

    if not candidates:
        common.log("لا يوجد خبر جديد منذ %s ساعة. لن يُنشر شيء." % cfg.get("lookback_hours", 36))
        return 0

    candidates.sort(key=lambda item: common.score_item(item, cfg, now), reverse=True)
    best = candidates[0]
    if cfg.get("enrich_from_page", True):
        best = common.enrich_item(best)

    if best.get("summary"):
        limit = int(cfg.get("summary_max_chars", 700))
        best["summary"] = common.trim_summary(common.strip_nav(best["summary"]), limit)

    translated = True
    # الترجمة الآلية تُستخدم في الوضع التلقائي فقط. في الوضع اليدوي يكتب الوكيل المشرف
    # المنشور بصيغة القناة (فصحى + شو تعمل + لازم تنبّه)، فلا داعي لترجمة آلية خام.
    if mode == "auto" and (cfg.get("translation") or {}).get("enabled"):
        try:
            common.translate_item(best, cfg)
            common.log("تمت ترجمة الخبر إلى العربية.")
        except common.BotError as exc:
            translated = False
            common.log("تعذرت الترجمة: %s — سيُرسل الخبر بلغة المصدر." % exc)

    post = common.format_post(best, cfg, translated=translated)
    common.log("الخبر المختار: [%s] %s (%s)" % (
        best.get("source", "?"), best.get("title", "")[:90], common.local_time(best.get("published"))))

    if dry_run:
        common.log("----- بداية المنشور (تجربة بدون إرسال) -----")
        print(post, flush=True)
        common.log("----- نهاية المنشور -----")
        return 0

    owner = common.owner_chat_id()

    if mode == "auto":
        try:
            publish_now(best, post, state, owner)
        except common.BotError as exc:
            common.log("فشل النشر التلقائي: %s" % exc)
            try:
                common.telegram("sendMessage", {
                    "chat_id": owner,
                    "text": "⚠️ الوضع تلقائي، لكن النشر على القناة فشل:\n%s\n\nالخبر محفوظ كمسودة، وتقدر تنشره بالزر." % str(exc)[:500],
                    "reply_markup": common.draft_keyboard(best["key"]),
                    "disable_web_page_preview": True,
                })
                record(state, best, post, "drafted")
            except common.BotError:
                pass
        state["last_draft_run"] = common.now_iso()
        common.prune_state(state)
        common.save_state_merged(state, baseline, args.state)
        return 0

    # الوضع اليدوي: لا نرسل ترجمة آلية خام. نسجّل الخبر في قائمة الصياغة وننبّه المالك
    # بسطرين، ثم يُرسل المنشور النهائي بصيغة القناة (send_manual.py) بزرّي النشر والتجاهل.
    notice = "🔔 خبر جديد للقناة\n%s\n%s\n\nسأرسل المنشور بصيغة القناة بعد قليل." % (
        best.get("title", "")[:200], best.get("link", ""))
    result = common.telegram("sendMessage", {
        "chat_id": owner,
        "text": notice,
        "disable_web_page_preview": True,
    })

    stamp = common.now_iso()
    state.setdefault("compose_queue", {})[best["key"]] = {
        "ts": stamp,
        "status": "pending",
        "title": best.get("title", "")[:300],
        "source": best.get("source", ""),
        "link": best.get("link", ""),
        "published": best["published"].isoformat() if best.get("published") else "",
        "summary": (best.get("summary") or "")[:1500],
        "notice_message_id": result.get("message_id"),
    }
    state.setdefault("items", {})[best["key"]] = {
        "status": "queued",
        "ts": stamp,
        "title": best.get("title", "")[:200],
        "source": best.get("source", ""),
        "link": best.get("link", ""),
        "message_id": result.get("message_id"),
        "provider": "",
        "chars": 0,
    }
    state["last_draft_run"] = common.now_iso()
    common.prune_state(state)
    common.save_state_merged(state, baseline, args.state)
    common.log("أُضيف الخبر إلى قائمة الصياغة وأُرسل تنبيه (message_id=%s)." % result.get("message_id"))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except common.BotError as exc:
        common.fail(str(exc))


