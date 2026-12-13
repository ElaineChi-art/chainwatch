/* 鏈上監控規則引擎：每條規則都可解釋、可調參數、附依據出處。瀏覽器與 Node 共用。 */
(function (G) {
'use strict';
const H = 3600e3;
const FATF = 'FATF《Virtual Assets Red Flag Indicators of ML/TF》(2020/9)';
const TW12 = '《提供虛擬資產服務之事業或人員防制洗錢及打擊資恐辦法》第12條：交易監控應包括「監控態樣、參數設定、金額門檻」';
const SEV = { crit: 4, high: 3, mid: 2, low: 1 };
const SEVN = { crit: '嚴重', high: '高', mid: '中', low: '低' };
// 參數（單位：USDT、小時、筆數）；預設值可在介面調整
const DEF = {
  big: 15000,          // R5 大額單筆
  trThr: 900,          // R6 拆分：低於此值的轉帳（約新台幣 3 萬，Travel Rule 門檻）
  trLow: 0.6,          // R6 拆分：門檻的幾成以上才算「刻意壓在門檻下」
  trN: 5,              // R6 拆分：24 小時內幾筆
  pass: 0.9,           // R7 快進快出：轉出佔轉入比例
  passH: 24,           // R7 時窗
  passMin: 3000,       // R7 轉入至少多少才看
  fanIn: 10,           // R8 24 小時內不同轉入者數
  fanOut: 10,          // R9 24 小時內不同轉出對象數
  newD: 7,             // R10 新位址：首筆往來後幾天內
  newAmt: 10000,       // R10 新位址：累計轉入
  hopN: 3,             // R4 一跳曝險：對象至少接觸過幾個凍結位址
};
const RULES = [
  { id: 'R1', sev: 'crit', name: '本身已被 Tether 凍結', why: '位址已在 USDT 合約黑名單上（AddedBlackList 事件）', cite: 'Tether USDT（TRC20）合約事件，TronGrid 公開資料', params: [] },
  { id: 'R2', sev: 'crit', name: '與 OFAC 制裁位址往來', why: '往來對象在美國財政部 OFAC SDN 名單上', cite: FATF + '：「direct and indirect exposure links to known suspicious sources」；OFAC SDN', params: [] },
  { id: 'R3', sev: 'high', name: '與已凍結位址直接往來', why: '往來時對方已被 Tether 凍結，或之後被凍結', cite: FATF + '：「depositing funds from VA addresses that have been identified as holding stolen funds」', params: [] },
  { id: 'R4', sev: 'low', name: '一跳曝險', why: '往來對象本身接觸過多個凍結位址（可能是交易所熱錢包，需人工判斷）', cite: FATF + '：indirect exposure', params: ['hopN'] },
  { id: 'R5', sev: 'mid', name: '大額單筆', why: '單筆金額達門檻', cite: TW12, params: ['big'] },
  { id: 'R6', sev: 'low', name: '疑似拆分（壓在門檻下）', why: '24 小時內多筆金額都略低於門檻', cite: FATF + '：「Structuring VA transactions … in amounts under record-keeping or reporting thresholds」', params: ['trThr', 'trLow', 'trN'] },
  { id: 'R7', sev: 'low', name: '快進快出', why: '收到款項後短時間內幾乎全數轉出', cite: FATF + '：「immediately withdrawing the VAs … effectively turns the exchange/VASP into an ML mixer」', params: ['pass', 'passH', 'passMin'] },
  { id: 'R8', sev: 'low', name: '集中收款', why: '24 小時內收到很多不同來源的款項（人頭帳戶常見，本文分析）', cite: '本文分析：參照 ' + FATF + '「multiple high-value transactions in short succession」', params: ['fanIn'] },
  { id: 'R9', sev: 'low', name: '分散轉出', why: '24 小時內轉給很多不同對象', cite: FATF + '：「Transferring VAs immediately to multiple VASPs」', params: ['fanOut'] },
  { id: 'R10', sev: 'mid', name: '新位址即大額', why: '首次往來後短期內就有大額轉入', cite: FATF + '：「to a newly created or to a previously inactive account」', params: ['newD', 'newAmt'] },
  { id: 'C1', sev: 'high', name: '組合：新位址＋大額單筆', why: '同時命中 R10 與 R5。回測中這個組合最能區分之後被凍結的位址（本文分析）', cite: '本系統回測（凍結組 vs 隨機對照組）', params: [] },
];
const PN = { big: '大額門檻（USDT）', trThr: '拆分門檻（USDT）', trLow: '低於門檻的幾成以上', trN: '24 小時內筆數', pass: '轉出比例', passH: '時窗（小時）', passMin: '轉入至少（USDT）', fanIn: '不同轉入者數', fanOut: '不同轉出對象數', newD: '首筆後幾天內', newAmt: '累計轉入（USDT）', hopN: '對象接觸凍結位址數' };

// txs: [{ts, dir(+1入 -1出), cp, v, tx}]，ctx: {self:{frozen,ofac}, flag(cp)->{frozenAt,ofac,hop}, t0}
function evaluate(txs, P, ctx) {
  P = Object.assign({}, DEF, P || {}); const hits = [];
  const add = (id, detail, ev, extra) => { const r = RULES.find(x => x.id === id); hits.push(Object.assign({ id, sev: r.sev, name: r.name, why: r.why, cite: r.cite, detail, ev: [...new Set(ev)] }, extra || {})); };
  const T = [...txs].sort((a, b) => a.ts - b.ts).map((x, i) => Object.assign({ i }, x));
  if (ctx.self && ctx.self.frozen) add('R1', '凍結時間 ' + fmt(ctx.self.frozen), []);
  // R2 R3 R4
  const byCp = {}; T.forEach(x => (byCp[x.cp] = byCp[x.cp] || []).push(x));
  const o = [], f = [], h = [];
  for (const [cp, xs] of Object.entries(byCp)) {
    const fl = ctx.flag(cp) || {};
    if (fl.ofac) o.push([cp, xs]);
    if (fl.frozenAt) f.push([cp, xs, fl.frozenAt]);
    else if (fl.hop && fl.hop[0] >= P.hopN) h.push([cp, xs, fl.hop]);
  }
  const sum = xs => xs.reduce((s, x) => s + x.v, 0);
  if (o.length) add('R2', o.map(([cp, xs]) => `${short(cp)} ${xs.length} 筆 ${money(sum(xs))}`).join('；'), o.flatMap(([, xs]) => xs.map(x => x.i)));
  if (f.length) add('R3', f.length + ' 個凍結位址：' + f.slice(0, 4).map(([cp, xs, at]) => `${short(cp)}（${xs.some(x => x.dir > 0) ? '轉入' : ''}${xs.some(x => x.dir < 0) ? '轉出' : ''} ${money(sum(xs))}）`).join('；') + (f.length > 4 ? '…' : ''), f.flatMap(([, xs]) => xs.map(x => x.i)), { cps: f.map(x => x[0]) });
  if (h.length) add('R4', h.length + ' 個對象曾與多個凍結位址往來：' + h.slice(0, 3).map(([cp, xs, hp]) => `${short(cp)}（接觸 ${hp[0]} 個）`).join('；'), h.flatMap(([, xs]) => xs.map(x => x.i)), { cps: h.map(x => x[0]) });
  // R5
  const big = T.filter(x => x.v >= P.big);
  if (big.length) add('R5', `${big.length} 筆 ≥ ${money(P.big)}，最大 ${money(Math.max(...big.map(x => x.v)))}`, big.map(x => x.i));
  // 24h 滑動窗
  const win = (pred, need, key) => { let best = null; const xs = T.filter(pred); let j = 0;
    for (let i = 0; i < xs.length; i++) { while (xs[i].ts - xs[j].ts > 24 * H) j++; const w = xs.slice(j, i + 1); const k = key ? new Set(w.map(key)).size : w.length; if (k >= need && (!best || k > best.k)) best = { k, w }; } return best; };
  const st = win(x => x.v < P.trThr && x.v >= P.trThr * P.trLow, P.trN);
  if (st) add('R6', `24 小時內 ${st.k} 筆介於 ${money(P.trThr * P.trLow)}–${money(P.trThr)}`, st.w.map(x => x.i));
  // R7 快進快出：每筆轉入後 passH 小時內的轉出合計
  let pbest = null;
  T.forEach(x => { if (x.dir < 0 || x.v < P.passMin) return; const outs = T.filter(y => y.dir < 0 && y.ts >= x.ts && y.ts - x.ts <= P.passH * H); const s = sum(outs);
    if (s >= x.v * P.pass && (!pbest || x.v > pbest.v)) pbest = { v: x.v, s, ev: [x.i, ...outs.map(y => y.i)], dt: outs.length ? (outs[outs.length - 1].ts - x.ts) / H : 0 }; });
  if (pbest) add('R7', `收到 ${money(pbest.v)} 後 ${pbest.dt.toFixed(1)} 小時內轉出 ${money(pbest.s)}`, pbest.ev);
  const fi = win(x => x.dir > 0, P.fanIn, x => x.cp); if (fi) add('R8', `24 小時內 ${fi.k} 個不同來源轉入，共 ${money(sum(fi.w))}`, fi.w.map(x => x.i));
  const fo = win(x => x.dir < 0, P.fanOut, x => x.cp); if (fo) add('R9', `24 小時內轉給 ${fo.k} 個不同對象，共 ${money(sum(fo.w))}`, fo.w.map(x => x.i));
  if (T.length && T.length < 200) { const t1 = T[0].ts; const early = T.filter(x => x.dir > 0 && x.ts - t1 <= P.newD * 24 * H); const s = sum(early);
    if (s >= P.newAmt) add('R10', `首筆往來（${fmt(t1)}）後 ${P.newD} 天內轉入 ${money(s)}`, early.map(x => x.i)); }
  if (hits.some(x => x.id === 'R10') && hits.some(x => x.id === 'R5')) add('C1', '同時命中「新位址即大額」與「大額單筆」', hits.filter(x => x.id === 'R10' || x.id === 'R5').flatMap(x => x.ev));
  // 使用者調整的嚴重度／停用
  const ov = P.sev || {}; for (let k = hits.length - 1; k >= 0; k--) { const o = ov[hits[k].id]; if (o === 'off') hits.splice(k, 1); else if (o) hits[k].sev = o; }
  hits.sort((a, b) => SEV[b.sev] - SEV[a.sev]);
  const score = Math.min(100, hits.reduce((s, x) => s + { crit: 60, high: 25, mid: 12, low: 4 }[x.sev], 0));
  const level = hits.length ? hits[0].sev : 'none';
  return { hits, score, level, txs: T };
}
const money = v => (v >= 1e6 ? (v / 1e6).toFixed(2) + 'M' : v >= 1e4 ? (v / 1e3).toFixed(1) + 'K' : Math.round(v).toLocaleString()) + ' USDT';
const short = a => a.slice(0, 6) + '…' + a.slice(-4);
const fmt = t => { const d = new Date(t + 8 * H); return d.toISOString().slice(0, 16).replace('T', ' '); };

// 回測：bt.json 的壓縮格式
function backtest(bt, P, hop) {
  const res = { tp: 0, fn: 0, fp: 0, tn: 0, byRule: {} };
  RULES.forEach(r => res.byRule[r.id] = { p: 0, n: 0 });
  for (const [label, t0, cps, rows] of bt.rows) {
    const txs = rows.map(([dt, dir, ci, v]) => ({ ts: t0 - dt * 1000, dir, cp: 'c' + ci, v }));
    const r = evaluate(txs, P, { self: {}, flag: cp => { const c = cps[+cp.slice(1)]; return { frozenAt: c[0], ofac: c[1] }; } });
    const hit = r.hits.some(x => SEV[x.sev] >= SEV[(P && P.alertAt) || 'high']);
    if (label) hit ? res.tp++ : res.fn++; else hit ? res.fp++ : res.tn++;
    new Set(r.hits.map(x => x.id)).forEach(id => res.byRule[id][label ? 'p' : 'n']++);
  }
  return res;
}
const API = { evaluate, backtest, RULES, DEF, PN, SEV, SEVN, money, short, fmt };
if (typeof module !== 'undefined' && module.exports) module.exports = API; else G.CW = API;
})(typeof window !== 'undefined' ? window : globalThis);
