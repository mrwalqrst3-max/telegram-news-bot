#!/usr/bin/env python3
"""سير العمل الثاني: يقرأ أوامر المالك وأزراره وينفّذها.

أوامر الخاص (من OWNER_CHAT_ID فقط):
- /auto    : الوضع التلقائي — المنشور يُنشر على القناة فوراً وقت الجدولة، مع إشعار قصير بعده.
- /manual  : الوضع اليدوي (الافتراضي) — مسودة على الخاص بزرّي «نشر» و«تجاهل»، ولا نشر بدون موافقة.
- /status  : الوضع الحالي وآخر تشغيل والأرقام.
- /id      : رقم المحادثة.

الأزرار:
- «نشر»  -> يبعت المنشور للقناة مرة واحدة، ويؤكد.
- «تجاهل» -> يسجّله كمتجاهل ولا ينشر.
"""
from __future__ import annotations

import argparse
import copy
import re
import time
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import common  # noqa: E402

YIELD_CHECK_SECONDS = 60
TRANSIENT_RETRIES = 6
TRANSIENT_DELAY_SECONDS = 5
TRANSIENT_DELAYS = (5, 10, 20, 30, 30, 60)
TRANSIENT_ROUNDS = 6


def _is_transient(exc):
    """هل الخطأ عابر يستحق إعادة المحاولة؟

    يشمل انقطاع الاتصال، وأخطاء خادم تيليجرام 5xx (502/503/504) لأنها أعطال مؤقتة
    عند تيليجرام نفسه. رفض 4xx (توكن أو طلب خاطئ) ليس عابراً ولا يُعاد.
    """
    text = str(exc)
    if "تعذر الاتصال بتيليجرام" in text:
        return True
    if re.search(r'"error_code"\s*:\s*5\d\d', text) is not None:
        return True
    return re.search(r'"error_code"\s*:\s*429', text) is not None


def _retry_after_seconds(exc):
    """مدة الانتظار التي يطلبها تيليجرام عند 429 (retry_after)، أو None."""
    match = re.search(r'"retry_after"\s*:\s*(\d+)', str(exc))
    if not match:
        return None
    try:
        return max(1, int(match.group(1)))
    except (TypeError, ValueError):
        return None


def _transient_delay(attempt):
    """تباعد متزايد بين محاولات الأخطاء الشبكية: 5/10/20/30/30/60 ثانية."""
    index = min(max(attempt - 1, 0), len(TRANSIENT_DELAYS) - 1)
    return TRANSIENT_DELAYS[index]


def telegram_retry(method, payload=None, timeout=30, retries=TRANSIENT_RETRIES):
    """نداء تيليجرام مع إعادة محاولة لأخطاء الشبكة المؤقتة فقط.

    لا يُستخدم لإرسال المنشور إلى القناة: تكرار منشور هناك غير مقبول.
    """
    attempt = 0
    while True:
        attempt += 1
        try:
            return common.telegram(method, payload, timeout=timeout)
        except common.BotError as exc:
            if not _is_transient(exc) or attempt >= retries:
                raise
            delay = _retry_after_seconds(exc) or _transient_delay(attempt)
            common.log(
                "خطأ مؤقت في %s (محاولة %d/%d): %s — إعادة المحاولة بعد %d ثوان."
                % (method, attempt, retries, exc, delay))
            time.sleep(delay)

HELP_TEXT = (
    "أوامر البوت:\n"
    "/auto — نشر تلقائي على القناة وقت الجدولة، مع إشعار بعد كل نشر.\n"
    "/manual — الوضع اليدوي: مسودة على الخاص بزرّي «نشر» و«تجاهل».\n"
    "/status — الوضع الحالي وآخر تشغيل.\n"
    "/id — رقم محادثتك (OWNER_CHAT_ID)."
)


def answer(callback_id, text=None, alert=False):
    payload = {"callback_query_id": callback_id}
    if text:
        payload["text"] = text[:190]
        payload["show_alert"] = bool(alert)
    try:
        telegram_retry("answerCallbackQuery", payload)
    except common.BotError as exc:
        common.log("تنبيه: تعذر الرد على الزر: %s" % exc)


def edit_message(chat_id, message_id, text, remove_keyboard=True):
    payload = {"chat_id": chat_id, "message_id": message_id, "text": text[:4000]}
    if remove_keyboard:
        payload["reply_markup"] = {"inline_keyboard": []}
    try:
        telegram_retry("editMessageText", payload)
    except common.BotError as exc:
        common.log("تنبيه: تعذر تعديل رسالة المسودة: %s" % exc)


def reply(chat_id, text):
    try:
        telegram_retry("sendMessage", {"chat_id": chat_id, "text": text,
                                       "disable_web_page_preview": True})
    except common.BotError as exc:
        common.log("تنبيه: تعذر إرسال الرد: %s" % exc)


def status_text(state):
    items = state.get("items") or {}
    drafts = state.get("drafts") or {}
    published = sum(1 for v in items.values() if v.get("status") == "published")
    ignored = sum(1 for v in items.values() if v.get("status") == "ignored")
    pending = sum(1 for v in drafts.values() if v.get("status") == "drafted")
    mode = common.get_mode(state)
    lines = [
        "الوضع الحالي: %s" % ("تلقائي (ينشر لحاله)" if mode == "auto" else "يدوي (بانتظار موافقتك)"),
        "آخر توليد منشور: %s" % (state.get("last_draft_run") or "لم يعمل بعد"),
        "آخر قراءة أزرار: %s" % (state.get("last_publish_run") or "لم يعمل بعد"),
        "منشورات نُشرت: %d" % published,
        "أخبار تُجوهلت: %d" % ignored,
        "مسودات بانتظارك: %d" % pending,
    ]
    if pending:
        lines.append("\nاضغط «نشر» أو «تجاهل» على المسودة المعلّقة.")
    lines.append("\n/auto للتبديل إلى التلقائي، /manual لليدوي.")
    return "\n".join(lines)


def handle_callback(query, state, owner):
    data = (query.get("data") or "").strip()
    sender = str((query.get("from") or {}).get("id", ""))
    callback_id = query.get("id")
    message = query.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    message_id = message.get("message_id")

    if sender != str(owner):
        answer(callback_id, "غير مصرح.", alert=True)
        common.log("تم تجاهل ضغط زر من معرّف غير المالك: %s" % sender)
        return

    if ":" not in data:
        answer(callback_id, "زر غير معروف.")
        return
    action, key = data.split(":", 1)
    draft = (state.get("drafts") or {}).get(key)
    if not draft:
        answer(callback_id, "انتهت صلاحية هذه المسودة أو نُشرت سابقاً.", alert=True)
        return
    status = draft.get("status")
    if status == "published":
        answer(callback_id, "هذا الخبر نُشر بالفعل.")
        return
    if status == "ignored":
        answer(callback_id, "هذا الخبر متجاهل بالفعل.")
        return

    if action == "i":
        draft["status"] = "ignored"
        draft["ts"] = common.now_iso()
        state.setdefault("items", {}).setdefault(key, {})["status"] = "ignored"
        answer(callback_id, "تم التجاهل، لن يُنشر.")
        if chat_id and message_id:
            edit_message(chat_id, message_id,
                         "🗑 تم التجاهل، ولن يُنشر هذا الخبر.\n\n" + draft.get("text", ""))
        common.log("تجاهل المالك الخبر: %s" % draft.get("title", "")[:80])
        return

    if action == "p":
        channel = common.channel_id()
        try:
            result = common.telegram("sendMessage", {
                "chat_id": channel,
                "text": draft.get("text", ""),
                "disable_web_page_preview": False,
            })
        except common.BotError as exc:
            answer(callback_id, "فشل النشر: %s" % exc, alert=True)
            common.log("فشل النشر على القناة: %s" % exc)
            return
        draft["status"] = "published"
        draft["ts"] = common.now_iso()
        draft["channel_message_id"] = result.get("message_id")
        item = state.setdefault("items", {}).setdefault(key, {})
        item["status"] = "published"
        item["ts"] = common.now_iso()
        item["channel_message_id"] = result.get("message_id")
        answer(callback_id, "نُشر على القناة ✅")
        if chat_id and message_id:
            edit_message(chat_id, message_id, "✅ نُشر على القناة.\n\n" + draft.get("text", ""))
        common.log("نُشر على القناة: %s" % draft.get("title", "")[:80])
        return

    answer(callback_id, "زر غير معروف.")


def handle_message(message, state, owner):
    chat_id = (message.get("chat") or {}).get("id")
    text = (message.get("text") or "").strip()
    if not chat_id:
        return
    chat = str(chat_id)
    command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""

    if command in ("/id", "/chatid"):
        reply(chat_id, "رقم محادثتك: %s\n\n%s" % (chat_id, HELP_TEXT))
        return

    if chat != str(owner):
        reply(chat_id, "هذا بوت خاص، والأوامر تُقبل من المالك فقط.")
        common.log("تم تجاهل أمر من معرّف غير المالك: %s" % chat)
        return

    if command == "/auto":
        state["mode"] = "auto"
        state["mode_changed_at"] = common.now_iso()
        reply(chat_id, "تم التحويل إلى الوضع التلقائي ✅\n"
                       "من الآن، المنشور يُنشر على القناة مباشرة وقت الجدولة، ويصلك إشعار قصير بعده.\n"
                       "التغيير يسري من التشغيل القادم (خلال 10 دقائق كحد أقصى).\n"
                       "/manual للرجوع إلى اليدوي.")
        common.log("المالك بدّل الوضع إلى auto")
        return

    if command == "/manual":
        state["mode"] = "manual"
        state["mode_changed_at"] = common.now_iso()
        reply(chat_id, "تم التحويل إلى الوضع اليدوي ✅\n"
                       "من الآن، تصلك مسودة على الخاص بزرّي «نشر» و«تجاهل»، ولا يُنشر شيء بدون ضغطك.\n"
                       "/auto للرجوع إلى التلقائي.")
        common.log("المالك بدّل الوضع إلى manual")
        return

    if command == "/status":
        reply(chat_id, status_text(state))
        return

    if command in ("/start", "/help"):
        reply(chat_id, HELP_TEXT)
        return

    reply(chat_id, "ما فهمت الأمر.\n\n" + HELP_TEXT)


def drain(offset, state, owner, budget_seconds, persist):
    """يسحب تحديثات تيليجرام ويعالجها. budget_seconds=0 يعني دورة واحدة سريعة."""
    handled = 0
    watch = budget_seconds > 0
    deadline = time.monotonic() + budget_seconds
    last_yield_check = time.monotonic()
    passes = 0
    transient_failures = 0
    while True:
        if watch:
            if time.monotonic() >= deadline:
                break
            if time.monotonic() - last_yield_check >= YIELD_CHECK_SECONDS:
                last_yield_check = time.monotonic()
                if common.draft_run_waiting():
                    common.log("في تشغيل draft في الانتظار: إنهاء الجلسة ليسرع بدءه.")
                    break
            poll_timeout = 25
        else:
            if passes >= 5:
                break
            poll_timeout = 0
        passes += 1
        try:
            updates = telegram_retry("getUpdates", {
                "offset": offset,
                "timeout": poll_timeout,
                "limit": 50,
                "allowed_updates": ["callback_query", "message"],
            }, timeout=poll_timeout + 15)
        except common.BotError as exc:
            if "409" in str(exc):
                common.log("تعارض getUpdates: تشغيل آخر يقرأ نفس البوت. إعادة المحاولة بعد 5 ثوان.")
                time.sleep(5)
                continue
            if _is_transient(exc):
                transient_failures += 1
                delay = _retry_after_seconds(exc) or _transient_delay(transient_failures)
                if transient_failures <= TRANSIENT_ROUNDS:
                    common.log(
                        "خطأ مؤقت في getUpdates (%d/%d): متابعة المراقبة بعد %d ثوان."
                        % (transient_failures, TRANSIENT_ROUNDS, delay))
                    time.sleep(delay)
                    continue
                common.log(
                    "أخطاء مؤقتة متكررة في getUpdates (تجاوز %d محاولات): متابعة المراقبة بعد 60 ثانية بلا إنهاء التشغيل."
                    % TRANSIENT_ROUNDS)
                time.sleep(60)
                transient_failures = 0
                continue
            raise
        transient_failures = 0
        if not updates:
            persist(offset)
            if not watch:
                break
            continue
        for update in updates:
            update_id = int(update.get("update_id", 0))
            offset = max(offset, update_id + 1)
            if "callback_query" in update:
                handle_callback(update["callback_query"], state, owner)
                handled += 1
            elif "message" in update:
                handle_message(update["message"], state, owner)
                handled += 1
        persist(offset)
    return handled, offset


def main():
    parser = argparse.ArgumentParser(description="معالجة أوامر المالك وأزرار النشر والتجاهل")
    parser.add_argument("--config", default=None)
    parser.add_argument("--state", default=None)
    parser.add_argument("--watch-minutes", type=float,
                        default=float(os.environ.get("WATCH_MINUTES") or 0),
                        help="المدة التي يظل فيها يستمع للأزرار قبل أن ينتهي (0 = دورة واحدة)")
    args = parser.parse_args()

    common.load_config(args.config)  # تحقق مبكر من صحة الإعداد
    state = common.load_state(args.state)
    baseline = copy.deepcopy(state)
    owner = common.owner_chat_id()

    offset = int(state.get("offset") or 0)

    def persist(current_offset):
        nonlocal baseline
        state["offset"] = current_offset
        state["last_publish_run"] = common.now_iso()
        common.prune_state(state)
        try:
            baseline = common.save_state_merged(state, baseline, args.state)
        except common.BotError as exc:
            common.log("تنبيه: %s" % exc)

    budget = max(0.0, args.watch_minutes * 60.0)
    common.log("بدء المراقبة: %s" % ("%.0f دقيقة" % args.watch_minutes if budget else "دورة واحدة"))

    handled, offset = drain(offset, state, owner, budget, persist)
    persist(offset)
    common.log("انتهت الدورة: عولج %d تحديثاً، الوضع=%s، offset=%d." % (
        handled, common.get_mode(state), offset))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception as exc:  # noqa: BLE001
        common.log("خطأ: %s" % exc)
        sys.exit(1)


