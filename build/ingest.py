"""雲端排程：擷取 TRON USDT 凍結事件、OFAC 制裁位址、凍結前金流，產出監控台資料。
全部來自公開來源；每筆資料都保留交易雜湊可回查。"""
import json, os, time, collections, urllib.request, datetime as D
import tron
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW, OUT = os.path.join(ROOT, 'raw'), os.path.join(ROOT, 'docs', 'data')
os.makedirs(RAW, exist_ok=True); os.makedirs(OUT, exist_ok=True)
EV = ['AddedBlackList', 'RemovedBlackList', 'DestroyedBlackFunds']
PROFILE_DAYS = int(os.environ.get('PROFILE_DAYS', 30))
PRE_H = 72  # 凍結前觀察時窗（小時）

def load(p, d):
    try: return json.load(open(p))
    except Exception: return d
def dump(p, x): json.dump(x, open(p, 'w'), ensure_ascii=False, separators=(',', ':'))

def update_events():
    for n in EV:
        p = os.path.join(RAW, n + '.json'); cur = load(p, [])
        since = cur[-1]['block_timestamp'] + 1 if cur else 0
        new = tron.events(n, since)
        seen = {(x['transaction_id'], x['event_index']) for x in cur[-2000:]}
        new = [x for x in new if (x['transaction_id'], x['event_index']) not in seen]
        cur += new; dump(p, cur); print(n, '+', len(new), '=', len(cur))

def ofac():
    url = 'https://raw.githubusercontent.com/0xB10C/ofac-sanctioned-digital-currency-addresses/lists/sanctioned_addresses_{}.txt'
    res = {}
    for c in ['TRX', 'USDT', 'ETH']:
        try:
            with urllib.request.urlopen(urllib.request.Request(url.format(c), headers={'User-Agent': 'chainwatch/1.0'}), timeout=30) as r:
                res[c] = sorted({l.strip() for l in r.read().decode().splitlines() if l.strip()})
        except Exception as e: print('ofac', c, e); res[c] = load(os.path.join(OUT, 'ofac.json'), {}).get('lists', {}).get(c, [])
    tronset = sorted({a for v in res.values() for a in v if a.startswith('T') and len(a) == 34})
    dump(os.path.join(OUT, 'ofac.json'), {'src': 'OFAC SDN（經 github.com/0xB10C/ofac-sanctioned-digital-currency-addresses 每日解析）', 'at': int(time.time() * 1000), 'tron': tronset, 'lists': res})
    return set(tronset)

def fx():
    try:
        with urllib.request.urlopen('https://open.er-api.com/v6/latest/USD', timeout=30) as r: d = json.load(r)
        return {'twd': d['rates']['TWD'], 'at': d.get('time_last_update_utc'), 'src': 'open.er-api.com（USD→TWD）'}
    except Exception as e:
        print('fx', e); return load(os.path.join(OUT, 'meta.json'), {}).get('fx')

def blacklist():
    st = {}
    for x in load(os.path.join(RAW, 'AddedBlackList.json'), []):
        a = tron.hex2tron(x['result']['_user']); st.setdefault(a, {})['add'] = x['block_timestamp']; st[a]['tx'] = x['transaction_id']
    for x in load(os.path.join(RAW, 'RemovedBlackList.json'), []):
        a = tron.hex2tron(x['result']['_user']); st.setdefault(a, {})['rm'] = x['block_timestamp']
    for x in load(os.path.join(RAW, 'DestroyedBlackFunds.json'), []):
        a = tron.hex2tron(x['result']['_blackListedUser']); s = st.setdefault(a, {})
        s['burn'] = s.get('burn', 0) + int(x['result']['_balance']) / 1e6; s['burnAt'] = x['block_timestamp']
    for a, s in st.items(): s['on'] = 'add' in s and s.get('rm', 0) < s['add']
    return st

def profiles(st, ofacset):
    """最近 PROFILE_DAYS 天被凍結的位址：抓凍結前最近 200 筆 USDT 轉帳。已抓過的沿用。"""
    cache = load(os.path.join(RAW, 'profiles.json'), {})
    now = max((s.get('add', 0) for s in st.values()), default=0)
    todo = [a for a, s in st.items() if s.get('add', 0) > now - PROFILE_DAYS * 864e5 and a not in cache]
    print('profiles todo', len(todo))
    for i, a in enumerate(todo):
        try:
            d = tron.get(f'/v1/accounts/{a}/transactions/trc20', {'limit': 200, 'contract_address': tron.USDT, 'only_confirmed': 'true', 'max_timestamp': st[a]['add']})
            cache[a] = [[x['block_timestamp'], x['from'], x['to'], round(int(x['value']) / 1e6, 2), x['transaction_id']] for x in d.get('data', []) if x.get('type') == 'Transfer']  # 排除 Approval（授權額度不是金流）
        except Exception as e: print('skip', a, e)
        time.sleep(0.3)
        if i % 50 == 49: dump(os.path.join(RAW, 'profiles.json'), cache)
    dump(os.path.join(RAW, 'profiles.json'), cache)
    return cache

def control(st):
    """對照組：最近活躍、從未被凍結的 USDT 位址隨機 150 個，每 7 天換一批。用來估算規則誤報率。"""
    import random
    p = os.path.join(RAW, 'control.json'); c = load(p, {})
    if c.get('at', 0) > time.time() * 1000 - 7 * 864e5 and c.get('rows'): return c
    d = tron.get(f'/v1/contracts/{tron.USDT}/events', {'event_name': 'Transfer', 'limit': 200, 'order_by': 'block_timestamp,desc', 'only_confirmed': 'true'})
    seen = set()
    fp = (d.get('meta') or {}).get('fingerprint'); evs = d.get('data', [])
    for _ in range(9):
        if not fp: break
        d = tron.get(f'/v1/contracts/{tron.USDT}/events', {'event_name': 'Transfer', 'limit': 200, 'order_by': 'block_timestamp,desc', 'only_confirmed': 'true', 'fingerprint': fp})
        evs += d.get('data', []); fp = (d.get('meta') or {}).get('fingerprint'); time.sleep(0.25)
    for x in evs: seen.add(tron.hex2tron(x['result']['from']))
    pool = sorted(a for a in seen if a not in st); random.seed(int(time.time() // 864e2)); pick = random.sample(pool, min(150, len(pool)))
    rows = {}
    for a in pick:
        try:
            d = tron.get(f'/v1/accounts/{a}/transactions/trc20', {'limit': 200, 'contract_address': tron.USDT, 'only_confirmed': 'true'})
            rows[a] = [[x['block_timestamp'], x['from'], x['to'], round(int(x['value']) / 1e6, 2), x['transaction_id']] for x in d.get('data', []) if x.get('type') == 'Transfer']
        except Exception as e: print('ctl skip', a, e)
        time.sleep(0.3)
    c = {'at': int(time.time() * 1000), 'rows': rows}; dump(p, c); print('control', len(rows)); return c

def backtest_data(st, prof, ctl, ofacset):
    """壓縮成規則回測用資料：每個位址 [標籤, 評估時點, 往來對象清單, 交易[相對秒, 方向, 對象索引, 金額]]。
    對象旗標：該對象的凍結時間（0=未凍結）、是否 OFAC。只把「評估時點以前」就被凍結的對象算成已知凍結，避免偷看答案。"""
    out = []
    def pack(a, txs, label, t0):
        cps, idx, rows = [], {}, []
        for ts, fr, to, v, tx in txs:
            cp = to if fr == a else fr
            if cp == a: continue
            if cp not in idx: idx[cp] = len(cps); s = st.get(cp, {}); cps.append([s.get('add', 0) if s.get('add', 0) and s.get('add', 0) < t0 else 0, 1 if cp in ofacset else 0])
            rows.append([int((t0 - ts) / 1000), 1 if to == a else -1, idx[cp], v])
        out.append([label, t0, cps, rows])
    for a, txs in prof.items(): pack(a, txs, 1, st[a]['add'])
    for a, txs in ctl['rows'].items(): pack(a, txs, 0, ctl['at'])
    dump(os.path.join(OUT, 'bt.json'), {'note': '1=之後被 Tether 凍結的位址（凍結前最近 200 筆）；0=隨機抽樣、從未被凍結的活躍位址（最近 200 筆）', 'n1': len(prof), 'n0': len(ctl['rows']), 'ctlAt': ctl['at'], 'rows': out})

def build():
    update_events(); ofacset = ofac(); st = blacklist(); prof = profiles(st, ofacset); f = fx()
    on = {a for a, s in st.items() if s['on']}
    backtest_data(st, prof, control(st), ofacset)
    # 名單（精簡）：[位址, 凍結時間, 解除時間, 銷毀金額]
    dump(os.path.join(OUT, 'blacklist.json'), {'src': 'Tether USDT（TRC20）合約 AddedBlackList／RemovedBlackList／DestroyedBlackFunds 事件，經 TronGrid 公開 API', 'rows': sorted([[a, s.get('add', 0), s.get('rm', 0), round(s.get('burn', 0), 2)] for a, s in st.items()], key=lambda r: -r[1])})
    # 凍結前金流與一跳曝險
    recent, hop = [], collections.defaultdict(lambda: {'n': 0, 'in': 0.0, 'out': 0.0, 'f': set()})
    for a, txs in prof.items():
        s = st.get(a, {}); t0 = s.get('add', 0)
        pre = [x for x in txs if x[0] >= t0 - PRE_H * 3600e3]
        inn = sum(x[3] for x in pre if x[2] == a); out = sum(x[3] for x in pre if x[1] == a)
        cps = collections.defaultdict(lambda: [0.0, 0.0, 0])
        for ts, fr, to, v, tx in txs:
            cp = to if fr == a else fr
            if cp == a: continue
            c = cps[cp]; c[0 if fr == a else 1] += v; c[2] += 1
            h = hop[cp]; h['f'].add(a); h['n'] += 1; h['out' if fr == a else 'in'] += v
        top = sorted(cps.items(), key=lambda kv: -(kv[1][0] + kv[1][1]))[:12]
        recent.append({'a': a, 't': t0, 'tx': s.get('tx'), 'on': s.get('on'), 'burn': s.get('burn', 0), 'n': len(txs), 'pre': {'in': round(inn, 2), 'out': round(out, 2), 'n': len(pre)},
                       'last': txs[0][0] if txs else 0, 'first': txs[-1][0] if txs else 0,
                       'cp': [[c, round(v[0], 2), round(v[1], 2), v[2], c in on, c in ofacset] for c, v in top],
                       'txs': txs[:60]})
    recent.sort(key=lambda r: -r['t'])
    dump(os.path.join(OUT, 'recent_tx.json'), {r['a']: r.pop('txs') for r in recent})
    dump(os.path.join(OUT, 'recent.json'), recent)
    # 一跳曝險索引：跟凍結位址有往來的位址（排除凍結位址本身）。接觸太多凍結位址的，多半是交易所或服務商充值熱錢包，另外標示。
    hx = {c: [len(h['f']), round(h['in']), round(h['out'])] for c, h in hop.items() if c not in on}
    dump(os.path.join(OUT, 'hop1.json'), {'note': f'最近 {PROFILE_DAYS} 天凍結位址的凍結前往來對象；[接觸凍結位址數, 從凍結位址收到 USDT, 轉給凍結位址 USDT]', 'rows': hx})
    # 統計
    day = collections.Counter(); mon_burn = collections.Counter()
    for a, s in st.items():
        if s.get('add'): day[D.datetime.utcfromtimestamp(s['add'] / 1000 + 8 * 3600).strftime('%Y-%m-%d')] += 1
        if s.get('burnAt'): mon_burn[D.datetime.utcfromtimestamp(s['burnAt'] / 1000 + 8 * 3600).strftime('%Y-%m')] += s['burn']
    meta = {'at': int(time.time() * 1000), 'fx': f, 'total': len(st), 'on': len(on), 'burnTotal': round(sum(s.get('burn', 0) for s in st.values())),
            'ofac': len(ofacset), 'recentDays': PROFILE_DAYS, 'preH': PRE_H,
            'days': sorted(day.items())[-120:], 'burnMon': sorted((k, round(v)) for k, v in mon_burn.items()),
            'lastEvent': max((s.get('add', 0) for s in st.values()), default=0)}
    dump(os.path.join(OUT, 'meta.json'), meta)
    print('done', meta['total'], meta['on'], len(recent), len(hx))

if __name__ == '__main__': build()
