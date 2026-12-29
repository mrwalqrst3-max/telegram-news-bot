"""اختبار محلي بلا توكن ولا شبكة تيليجرام: يستبدل طبقة تيليجرام بطبقة وهمية
ويتحقق من الوضعين (auto/manual)، والصلاحيات، ومنع التكرار، وتنقية التوكن."""
import json, os, sys
os.environ.update(TELEGRAM_BOT_TOKEN='TESTTOKEN123', OWNER_CHAT_ID='111', CHANNEL_ID='@testchan')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'scripts'))
import common, draft, publish

STATE = os.path.join(os.environ.get('TMPDIR', '/tmp'), 'news-bot-selftest-state.json')
if os.path.exists(STATE): os.remove(STATE)
common.STATE_PATH = STATE

calls = []
def fake(method, payload=None, timeout=30, token=None):
    calls.append((method, payload))
    if method == 'sendMessage':
        return {'message_id': 500 + len(calls)}
    return True
common.telegram = fake
draft.common.telegram = fake
publish.common.telegram = fake

# بلا شبكة: الترجمة تفشل عمداً في الاختبار (نفس سلوك غياب المفتاح والخدمة)
def _no_translate(item, cfg):
    raise common.BotError('اختبار بلا شبكة')
common.translate_item = _no_translate
draft.common.translate_item = _no_translate

def seed_draft(state, key='k-test'):
    stamp = common.now_iso()
    state.setdefault('drafts', {})[key] = {'ts': stamp, 'status': 'drafted', 'text': 'منشور تجريبي',
                                           'title': 't', 'source': 's', 'link': '', 'message_id': 1,
                                           'provider': 'manual', 'chars': 10}
    state.setdefault('items', {})[key] = {'status': 'drafted', 'ts': stamp, 'title': 't', 'source': 's',
                                          'link': '', 'message_id': 1, 'provider': 'manual', 'chars': 10}
    return key

print('== 1) manual: notice + compose queue, no raw draft')
sys.argv = ['draft.py']
rc = draft.main()
st = common.load_state()
d = [c for c in calls if c[0]=='sendMessage'][-1][1]
queue = st.get('compose_queue') or {}
print('   rc=', rc, '| mode=', st['mode'], '| keyboard:', 'reply_markup' in d, '| queue:', len(queue))
assert st['mode']=='manual' and 'reply_markup' not in d and len(queue)==1
q = list(queue.values())[0]
assert q['status']=='pending' and q['link']
print('   queued:', q['title'][:60], '|', q['source'])

print('== 2) same item is not drafted twice')
before = len([c for c in calls if c[0]=='sendMessage'])
sys.argv = ['draft.py']
draft.main()
after = len([c for c in calls if c[0]=='sendMessage'])
print('   new messages:', after - before)
assert after == before + 1  # التشغيل التالي يختار خبراً جديداً، ولا يعيد نفس الخبر

print('== 3) /auto from owner')
state = common.load_state()
publish.handle_message({'chat':{'id':111},'text':'/auto'}, state, '111')
print('   mode=', state['mode'])
assert state['mode']=='auto'

print('== 4) /manual from a stranger is refused')
publish.handle_message({'chat':{'id':999},'text':'/manual'}, state, '111')
print('   mode after stranger:', state['mode'])
assert state['mode']=='auto'

print('== 5) auto mode: publish straight to channel + short notice')
os.remove(STATE)
st = common.load_state(); st['mode']='auto'; common.save_state(st)
calls.clear()
sys.argv = ['draft.py']
draft.main()
st = common.load_state()
targets = [c[1]['chat_id'] for c in calls if c[0]=='sendMessage']
print('   recipients:', targets, '| status:', {k:v['status'] for k,v in st['items'].items()})
assert '@testchan' in targets and len(targets)==2

print('== 6) /status')
print(publish.status_text(common.load_state()))

print('== 7) ignore button: stranger refused, owner works')
os.remove(STATE); st = common.load_state(); st['mode']='manual'; common.save_state(st)
state = common.load_state()
key = seed_draft(state)
publish.handle_callback({'id':'cb1','data':'i:'+key,'from':{'id':999},'message':{'chat':{'id':111},'message_id':1}}, state, '111')
print('   after stranger:', state['drafts'][key]['status'])
assert state['drafts'][key]['status']=='drafted'
publish.handle_callback({'id':'cb2','data':'i:'+key,'from':{'id':111},'message':{'chat':{'id':111},'message_id':1}}, state, '111')
print('   after owner:', state['drafts'][key]['status'])
assert state['drafts'][key]['status']=='ignored'

print('== 8) publish button works once')
os.remove(STATE)
st = common.load_state(); st['mode']='manual'; common.save_state(st)
st = common.load_state(); key = seed_draft(st, 'k-pub')
calls.clear()
publish.handle_callback({'id':'cb3','data':'p:'+key,'from':{'id':111},'message':{'chat':{'id':111},'message_id':1}}, st, '111')
print('   sent to:', [c[1]['chat_id'] for c in calls if c[0]=='sendMessage'])
print('   status:', st['drafts'][key]['status'], '| channel msg:', st['drafts'][key].get('channel_message_id'))
assert st['drafts'][key]['status']=='published'
n_before = len([c for c in calls if c[0]=='sendMessage'])
publish.handle_callback({'id':'cb4','data':'p:'+key,'from':{'id':111},'message':{'chat':{'id':111},'message_id':1}}, st, '111')
print('   second press added messages:', len([c for c in calls if c[0]=='sendMessage']) - n_before)

print('== 9) token scrubbing in errors')
import importlib
real = importlib.reload(common).telegram
try:
    real('getMe', {}, timeout=15, token='123:FAKE_TOKEN_abc')
except common.BotError as e:
    msg = str(e)
    print('   error:', msg[:160])
    assert 'FAKE_TOKEN_abc' not in msg
print('== 10) state merge keeps both sides')
base = {'items': {'a': {'status': 'drafted'}}, 'drafts': {'a': {'status': 'drafted'}}, 'offset': 1, 'mode': 'manual'}
mine = json.loads(json.dumps(base))
mine['items']['a']['status'] = 'published'
mine['drafts'].pop('a')
mine['offset'] = 7
other = json.loads(json.dumps(base))
other['items']['b'] = {'status': 'drafted'}
other['drafts']['b'] = {'status': 'drafted'}
items, drafts, queue, removed, fields = common._state_diff(base, mine)
merged = common._apply_diff(other, mine, items, drafts, queue, removed, fields)
print('   items:', sorted(merged['items']), '| drafts:', sorted(merged['drafts']), '| offset:', merged['offset'])
assert merged['items']['a']['status'] == 'published'
assert merged['items']['b']['status'] == 'drafted'
assert 'b' in merged['drafts'] and 'a' not in merged['drafts']
assert merged['offset'] == 7
mine_q = {'items': {}, 'drafts': {}, 'compose_queue': {'k1': {'status': 'pending'}}}
other_q = {'items': {}, 'drafts': {}, 'compose_queue': {'k0': {'status': 'composed'}}}
items, drafts, queue, removed, fields = common._state_diff({'items': {}, 'drafts': {}}, mine_q)
merged_q = common._apply_diff(other_q, mine_q, items, drafts, queue, removed, fields)
print('   queue merged:', sorted(merged_q['compose_queue']))
assert merged_q['compose_queue']['k1']['status'] == 'pending' and 'k0' in merged_q['compose_queue']

print('== 11) translation fallback helpers')
assert common._has_arabic('مرحبا') and not common._has_arabic('hello')
long_text = ('This is a sentence about a model. ' * 30).strip()
chunks = common._mm_chunks(long_text)
print('   chunks:', len(chunks), '| max bytes:', max(len(c.encode('utf-8')) for c in chunks))
assert all(len(c.encode('utf-8')) <= common.MYMEMORY_MAX_BYTES for c in chunks)
assert ' '.join(chunks).replace(' ', '') == long_text.replace(' ', '')
assert common._mm_chunks('') == []

print('== 12) nav stripping')
junk = ("Cloud Blog | Contact Sales | Get started for free\n"
        "Cloud Blog Solutions & Technology AI & Machine Learning Chrome Enterprise Compute Containers\n"
        "Our new sandbox runs a full stack in about 45 minutes and keeps the data on your network.")
clean = common.strip_nav(junk)
print('   kept:', clean)
assert 'Contact Sales' not in clean
assert 'Chrome Enterprise' not in clean
assert 'sandbox' in clean

print('== 13) provider order: gemini, then groq, then mymemory')
calls = []
def fake_gemini(title, summary, settings):
    calls.append('gemini'); return 'عنوان', 'ملخص'
def fake_groq(title, summary, settings):
    calls.append('groq'); return 'عنوان', 'ملخص'
def fake_mm(title, summary, timeout):
    calls.append('mymemory'); return 'عنوان', 'ملخص', 10
saved = (common._translate_gemini, common._translate_groq, common._translate_mymemory)
common._translate_gemini, common._translate_groq, common._translate_mymemory = fake_gemini, fake_groq, fake_mm
item = {'title': 'Hello', 'summary': 'World'}
os.environ['GEMINI_API_KEY'] = 'x'
common.translate_item(item, {'translation': {}})
assert calls[-1] == 'gemini' and item['translation_provider'] == 'gemini'
del os.environ['GEMINI_API_KEY']
os.environ['GROQ_API_KEY'] = 'x'
common.translate_item(item, {'translation': {}})
assert calls[-1] == 'groq'
del os.environ['GROQ_API_KEY']
common.translate_item(item, {'translation': {}})
assert calls[-1] == 'mymemory' and item['translation_provider'] == 'mymemory'
common._translate_gemini, common._translate_groq, common._translate_mymemory = saved
print('   order:', calls)

print('== 14) transient network retry in publish')
publish.TRANSIENT_DELAY_SECONDS = 0
tries = []
def flaky(method, payload=None, timeout=30, token=None):
    tries.append(method)
    if len(tries) < 3:
        raise common.BotError('تعذر الاتصال بتيليجرام (%s): <urlopen error [Errno 104] Connection reset by peer>' % method)
    return []
publish.common.telegram = flaky
res = publish.telegram_retry('getUpdates', {'offset': 0}, retries=3)
print('   transient attempts:', len(tries), '| result:', res)
assert len(tries) == 3 and res == []

tries.clear()
def refused(method, payload=None, timeout=30, token=None):
    tries.append(method)
    raise common.BotError('تيليجرام رفض %s: 401 Unauthorized' % method)
publish.common.telegram = refused
try:
    publish.telegram_retry('getUpdates', {'offset': 0}, retries=3)
    raise AssertionError('كان يجب أن يفشل بلا إعادة محاولة')
except common.BotError:
    pass
print('   non-transient attempts:', len(tries))
assert len(tries) == 1

tries.clear()
def always_down(method, payload=None, timeout=30, token=None):
    tries.append(method)
    raise common.BotError('تعذر الاتصال بتيليجرام (%s): timed out' % method)
publish.common.telegram = always_down
try:
    publish.telegram_retry('sendMessage', {'chat_id': 1, 'text': 'x'}, retries=3)
    raise AssertionError('كان يجب أن يستسلم بعد 3 محاولات')
except common.BotError:
    pass
print('   give-up attempts:', len(tries))
assert len(tries) == 3
publish.common.telegram = fake
publish.TRANSIENT_DELAY_SECONDS = 5

print('== 15) 5xx from Telegram counts as transient, 4xx does not')
assert publish._is_transient(common.BotError('تيليجرام رفض getUpdates: {"ok":false,"error_code":502,"description":"Bad Gateway"}'))
assert publish._is_transient(common.BotError('تعذر الاتصال بتيليجرام (getUpdates): timed out'))
assert not publish._is_transient(common.BotError('تيليجرام رفض sendMessage: {"ok":false,"error_code":401}'))
print('   classification ok')

print('\nALL TESTS PASSED')


