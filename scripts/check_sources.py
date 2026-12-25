#!/usr/bin/env python3
"""يتحقق من كل خلاصة في config.json: الرابط يعمل، والمحتوى خلاصة فعلية، وفيها عناصر."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import common  # noqa: E402


def main():
    cfg = common.load_config()
    failures = 0
    for source in cfg["sources"]:
        name = source.get("name", "?")
        try:
            items = common.fetch_source(source, max_items=5)
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print("✗ %-24s %s" % (name, str(exc)[:160]))
            continue
        if not items:
            failures += 1
            print("✗ %-24s لا عناصر مفهومة في الخلاصة" % name)
            continue
        newest = items[0]
        print("✓ %-24s %2d عنصر | %s | %s" % (
            name, len(items), common.local_time(newest.get("published")) or "بلا تاريخ",
            (newest.get("title") or "")[:60]))
    print("\nالمصادر: %d | الفاشلة: %d" % (len(cfg["sources"]), failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
