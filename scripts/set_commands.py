#!/usr/bin/env python3
"""يسجّل أوامر البوت في قائمة تيليجرام (setMyCommands).

القائمة تظهر للمالك فقط، لأن كل أوامر التغيير تُقبل من OWNER_CHAT_ID وحده.
النطاق الافتراضي (default) يحمل الأمر الوحيد المتاح لأي محادثة: /id.
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import common  # noqa: E402

# الأوامر المنفَّذة فعلاً في scripts/publish.py
OWNER_COMMANDS = [
    {"command": "status", "description": "الوضع الحالي وآخر تشغيل والأرقام"},
    {"command": "auto", "description": "نشر تلقائي على القناة وقت الجدولة"},
    {"command": "manual", "description": "الوضع اليدوي: مسودة تنتظر ضغطك"},
    {"command": "help", "description": "قائمة الأوامر وشرحها"},
    {"command": "id", "description": "رقم محادثتك"},
]

PUBLIC_COMMANDS = [
    {"command": "id", "description": "رقم محادثتك"},
]


def main():
    parser = argparse.ArgumentParser(description="تسجيل أوامر البوت في تيليجرام")
    parser.add_argument("--dry-run", action="store_true", help="اطبع القوائم فقط بلا نداء")
    args = parser.parse_args()

    owner = common.owner_chat_id()
    try:
        owner_chat = int(owner)
    except ValueError:
        raise common.BotError("OWNER_CHAT_ID ليس رقماً: %s" % owner)

    if args.dry_run:
        print("default:", [c["command"] for c in PUBLIC_COMMANDS])
        print("owner chat %s:" % owner_chat, [c["command"] for c in OWNER_COMMANDS])
        return 0

    common.telegram("setMyCommands", {
        "commands": PUBLIC_COMMANDS,
        "scope": {"type": "default"},
    })
    common.log("سُجّلت أوامر النطاق الافتراضي: %s" % ", ".join(c["command"] for c in PUBLIC_COMMANDS))

    common.telegram("setMyCommands", {
        "commands": OWNER_COMMANDS,
        "scope": {"type": "chat", "chat_id": owner_chat},
    })
    common.log("سُجّلت أوامر المالك: %s" % ", ".join(c["command"] for c in OWNER_COMMANDS))

    for label, scope in (
        ("default", {"type": "default"}),
        ("owner chat %s" % owner_chat, {"type": "chat", "chat_id": owner_chat}),
    ):
        try:
            got = common.telegram("getMyCommands", {"scope": scope})
        except common.BotError as exc:
            common.log("تنبيه: تعذر التحقق من %s الآن (%s) — التسجيل نفسه تمّ." % (label, exc))
            continue
        names = [c.get("command") for c in (got or [])]
        common.log("تحقق %s: %s" % (label, ", ".join(names) if names else "فارغ"))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except common.BotError as exc:
        common.fail(str(exc))
