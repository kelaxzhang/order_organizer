"""Meaningful accounting boundaries for the synthetic demonstration."""
import copy,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent/'demo'))
from balance_ledger import calculate
data=json.loads((Path(__file__).parents[1]/'samples/balance-dataset.json').read_text(encoding='utf-8'))
rows=data['rows'];base=calculate(rows)
assert [a['balance'] for a in base]==['7000000','300','0','3600000',None,'500']
assert sum(int(a['transfer_in'])-int(a['transfer_out']) for a in base)==0
assert base[0]['received']=='12000000'
assert base[0]['rows'][2]['state']=='重复凭证'
changed=copy.deepcopy(rows);changed[2]['credit']=13000000
assert calculate(changed)[0]['balance'] is None
changed=copy.deepcopy(rows);changed[17]['out']=0
assert calculate(changed)[4]['balance']=='7400000'
changed=copy.deepcopy(rows);changed[17]['out']=8000000
assert calculate(changed)[4]['balance']=='-600000'
changed=copy.deepcopy(rows);changed.pop(10)
assert calculate(changed)[0]['balance'] is None
changed=copy.deepcopy(rows);changed[10]['currency']='USD'
assert calculate(changed)[0]['balance'] is None
changed=copy.deepcopy(rows);changed.append(dict(rows[1],document='BEFORE-OPENING',date='2026-11-29',credit=999999))
assert calculate(changed)[0]['balance']=='7000000'
changed=copy.deepcopy(rows);changed.append(dict(rows[1],document='AFTER-CUTOFF',date='2026-12-03',credit=999999))
assert calculate(changed)[0]['balance']=='7000000'
changed=copy.deepcopy(rows);changed[0]['credit']=None
assert calculate(changed)[0]['balance'] is None
print('PASS: balances, currencies, duplicate/conflicting vouchers, paired transfers, hold, missing versus zero, negative balance and cutoffs')
