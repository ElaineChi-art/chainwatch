const CW=require('../docs/rules.js'),bt=require('../docs/data/bt.json');
for(const alertAt of ['high','mid']){const r=CW.backtest(bt,{alertAt});
console.log(alertAt,'凍結組命中',r.tp+'/'+(r.tp+r.fn),'對照組誤報',r.fp+'/'+(r.fp+r.tn));}
const r=CW.backtest(bt,{});for(const[k,v]of Object.entries(r.byRule))console.log(k,'凍結組',(v.p/bt.n1*100).toFixed(0)+'%','對照組',(v.n/bt.n0*100).toFixed(0)+'%');
