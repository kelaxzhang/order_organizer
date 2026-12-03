from pathlib import Path
import sys,json,importlib.util
sys.stdout.reconfigure(encoding='utf-8')
REPO=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('balance_ledger',REPO/'tools/demo/balance_ledger.py');mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
data=json.loads((REPO/'samples/dataset.json').read_text(encoding='utf-8'))
rows=mod.fixture(data['customers']);accounts=mod.calculate(rows)
out={'fictional':True,'as_of':data['as_of'],'rows':rows,'accounts':accounts,'source_name':'CFID模拟预转入账与客户余额.xlsx','rule':'期初余额 + 预付款入账 + 转入 - 转出 - 确认出库货值。内部转账成对记录；未放行不扣减；缺少金额依据时余额留空。'}
(REPO/'samples/balance-dataset.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
assert [a['balance'] for a in accounts]==['7000000','300','0','3600000',None,'500']
print(json.dumps([{k:a[k] for k in ['customer','currency','balance','status']} for a in accounts],ensure_ascii=False))
