#!/usr/bin/env python3
"""يرسل منشوراً جاهزاً من ملف نصي إلى محادثة المالك كمسودة بزرّي «نشر» و«تجاهل».

لا يُنشر شيء على القناة من هنا: النشر يحتاج ضغط المالك على زر «نشر» في محادثة البوت،
وسير عمل هذا الملف لا يحمل CHANNEL_ID أصلاً.

الاستخدام:
    python3 scripts/send_manual.py --file post-2026-12-29-papercut.md
"""
from __future__ import annotations

import argparse
import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import common  # noqa: E402

MAX_TEXT = 3900  # حد تيليجرام 4096، ونترك هامشاً للترويسة والتذييل.


def main():
    parser = argparse.ArgumentParser(description="إرسال منشور جاهز كمسودة إلى المالك")
    parser.add_argument("--file", default="", help="مسار ملف المنشور داخل المستودع")
    parser.add_argument("--text", default="", help="نص المنشور مباشرة (بديل عن --file)")
    parser.add_argument("--queue-key", default="", help="معرّف الخبر في compose_queue ليُعلَّم كمصاغ")
    parser.add_argument("--title", default="", help="عنوان قصير للسجل")
    parser.add_argument("--state", default=None)
    parser.add_argument("--dry-run", action="store_true", help="اطبع المنشور فقط بدون إرسال")
    args = parser.parse_args()

    inline = args.text or os.environ.get("DRAFT_TEXT", "").strip()
    path = args.file or os.environ.get("DRAFT_FILE", "").strip()
    queue_key = args.queue_key or os.environ.get("QUEUE_KEY", "").strip()

    if inline:
        text = inline
        origin = "inline:" + text[:60]
    else:
        if not path:
            raise common.BotError("لا نص محدد: مرّر --text أو --file (أو DRAFT_TEXT / DRAFT_FILE)")
        if not os.path.exists(path):
            raise common.BotError("الملف غير موجود: %s" % path)
        with open(path, encoding="utf-8") as fh:
            text = fh.read().strip()
        if not text:
            raise common.BotError("الملف فارغ: %s" % path)
        origin = path

    text = text.strip()
    if len(text) > MAX_TEXT:
        raise common.BotError("المنشور أطول من حد تيليجرام: %d حرفاً (الحد %d)" % (len(text), MAX_TEXT))

    key = common.item_key(origin + "|" + text[:200])
    state = common.load_state(args.state)
    baseline = copy.deepcopy(state)
    existing = (state.get("drafts") or {}).get(key) or {}
    if existing.get("status") in ("drafted", "published"):
        common.log("هذا المنشور أُرسل سابقاً (الحالة: %s) — لن يُكرر." % existing.get("status"))
        return 0

    title = (args.title or text.splitlines()[0])[:200]
    message = "📝 منشور جاهز للنشر على القناة\n\n" + text + "\n\n— لن يُنشر شيء حتى تضغط «نشر»."

    if args.dry_run:
        print(message, flush=True)
        return 0

    owner = common.owner_chat_id()
    result = common.telegram("sendMessage", {
        "chat_id": owner,
        "text": message,
        "reply_markup": common.draft_keyboard(key),
        "disable_web_page_preview": True,
    })
    stamp = common.now_iso()
    record = {
        "ts": stamp,
        "status": "drafted",
        "text": text,
        "title": title,
        "source": "منشور جاهز (يدوي)",
        "link": "",
        "message_id": result.get("message_id"),
        "provider": "manual",
        "chars": len(text),
    }
    state.setdefault("drafts", {})[key] = dict(record)
    state.setdefault("items", {})[key] = {
        "status": "drafted",
        "ts": stamp,
        "title": title,
        "source": "منشور جاهز (يدوي)",
        "link": "",
        "message_id": result.get("message_id"),
        "provider": "manual",
        "chars": len(text),
    }
    if queue_key and queue_key in (state.get("compose_queue") or {}):
        entry = state["compose_queue"][queue_key]
        entry["status"] = "composed"
        entry["draft_key"] = key
        entry["composed_ts"] = stamp
    common.prune_state(state)
    common.save_state_merged(state, baseline, args.state)
    common.log("أُرسل المنشور كمسودة إلى المالك (message_id=%s، key=%s)." % (result.get("message_id"), key))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except common.BotError as exc:
        common.fail(str(exc))
