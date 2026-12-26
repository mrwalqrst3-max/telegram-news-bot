#!/usr/bin/env python3
"""يُطلق التشغيل التالي في سلسلة publish حتى تبقى الأزرار مقروءة على الدوام.

يُستدعى في آخر تشغيل publish. لا يطبع أي توكن، ولا يُطلق سلسلة مكررة إذا كان
في طابور التشغيلات تشغيل publish آخر.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import common  # noqa: E402

MAX_CHAIN = 200

# طول الجلسة التي تُطلقها السلسلة. ثابت 50 حتى لا تنتقل قيمة اختبار
# (مثل watch_minutes=1) إلى السلسلة كلها.
CHAIN_WATCH_MINUTES = 50


def main():
    chain = str(os.environ.get("CHAIN", "true")).strip().lower()
    try:
        count = int(str(os.environ.get("CHAIN_COUNT") or "0").strip())
    except ValueError:
        count = 0
    watch = float(CHAIN_WATCH_MINUTES)

    if chain not in ("true", "1", "yes"):
        common.log("السلسلة موقوفة لهذا التشغيل (chain=false).")
        return 0

    if count >= MAX_CHAIN:
        common.log("توقف السلسلة: %d تشغيلاً متتالياً بلا توقف. الجدولة الساعية ستكمل." % count)
        return 0

    if common.draft_run_waiting():
        common.log("في تشغيل draft في الانتظار: لن تُطلق السلسلة حتى يبدأ.")
        return 0

    queued = common.queued_publish_runs()
    if queued is None:
        common.log("تنبيه: تعذر فحص طابور التشغيلات، لن تُطلق السلسلة الآن.")
        return 0
    if queued > 0:
        common.log("في %d تشغيل publish في الطابور: لن تُطلق سلسلة مكررة." % queued)
        return 0

    if common.dispatch_publish(int(round(watch)), count + 1):
        common.log("أُطلق التشغيل التالي في السلسلة (رقم %d)." % (count + 1))
        return 0
    common.log("تنبيه: تعذر إطلاق التشغيل التالي في السلسلة.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
