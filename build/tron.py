"""TRON 公開資料擷取（TronGrid，免金鑰）＋位址格式轉換。"""
import hashlib, json, time, urllib.request, urllib.parse
API = 'https://api.trongrid.io'
USDT = 'TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t'
B58 = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'

def b58(b):
    n = int.from_bytes(b, 'big'); s = ''
    while n: n, r = divmod(n, 58); s = B58[r] + s
    return '1' * (len(b) - len(b.lstrip(b'\0'))) + s

def hex2tron(h):
    h = h.lower().replace('0x', '')
    if len(h) == 40: h = '41' + h
    raw = bytes.fromhex(h); ck = hashlib.sha256(hashlib.sha256(raw).digest()).digest()[:4]
    return b58(raw + ck)

def get(path, params=None, tries=5):
    url = API + path + ('?' + urllib.parse.urlencode(params) if params else '')
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'chainwatch/1.0', 'Accept': 'application/json'})
            with urllib.request.urlopen(req, timeout=30) as r: return json.load(r)
        except Exception as e:
            if i == tries - 1: raise
            time.sleep(2 * (i + 1))

def events(name, since_ms=0, max_pages=400):
    """依時間由舊到新抓 USDT 合約事件。"""
    out, fp = [], None
    for _ in range(max_pages):
        p = {'event_name': name, 'limit': 200, 'order_by': 'block_timestamp,asc', 'only_confirmed': 'true'}
        if since_ms: p['min_block_timestamp'] = since_ms
        if fp: p['fingerprint'] = fp
        d = get(f'/v1/contracts/{USDT}/events', p)
        out += d.get('data', [])
        fp = (d.get('meta') or {}).get('fingerprint')
        if not fp: break
        time.sleep(0.25)
    return out

def trc20(addr, limit=200, pages=3):
    out, fp = [], None
    for _ in range(pages):
        p = {'limit': limit, 'contract_address': USDT, 'only_confirmed': 'true'}
        if fp: p['fingerprint'] = fp
        d = get(f'/v1/accounts/{addr}/transactions/trc20', p)
        out += d.get('data', []); fp = (d.get('meta') or {}).get('fingerprint')
        if not fp: break
        time.sleep(0.25)
    return out
