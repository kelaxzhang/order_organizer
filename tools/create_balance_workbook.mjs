import fs from 'node:fs/promises';
import path from 'node:path';
import {Workbook,SpreadsheetFile} from '@oai/artifact-tool';
const repo=path.resolve(process.argv[2]||path.join(import.meta.dirname,'..'));
const data=JSON.parse(await fs.readFile(path.join(repo,'samples/balance-dataset.json'),'utf8'));
const wb=Workbook.create(),summary=wb.worksheets.add('客户余额'),raw=wb.worksheets.add('预转入账单');
const last=7+data.rows.length,range=c=>`'预转入账单'!$${c}$8:$${c}$${last}`;
for(const [s,end,title] of [[summary,'J','客户余额对账演示'],[raw,'M','预付款、内部转账与出库流水']]){
 s.showGridLines=false;s.getRange(`A1:${end}${s===raw?last:16}`).format={font:{name:'Microsoft YaHei',size:10,color:'#292d27'},verticalAlignment:'center'};
 s.getRange(`B2:${end}2`).format.borders={bottom:{style:'thin',color:'#d3cdbf'}};s.getRange('B2').values=[[title]];s.getRange('B2').format.font={size:14,bold:true};s.getRange('B3').values=[[s.name]];s.getRange('B5').values=[['全部为虚构资料，截止2026-12-02。期初为2026-11-30日终余额。']];s.getRange('B5').format.font={italic:true,color:'#555b4e'};
 s.getRange(`B7:${end}7`).format={fill:'#F2F2F2',font:{bold:true},horizontalAlignment:'center',rowHeight:14};s.getRange(`B8:${end}${s===raw?last:13}`).format.rowHeight=14;
 s.getRange(`A1:A${last}`).format.columnWidth=2.5546875;s.getRange('A2').values=[['x']];s.getRange('A2').format.font={color:'#d3cdbf'};
}
summary.getRange('B6').values=[['余额 = 期初 + 预付款 + 转入 - 转出 - 确认出库货值。各币种独立。']];
summary.getRange('B7:J7').values=[['客户','币种','期初余额','预付款入账','内部转入','内部转出','确认出库货值','客户余额','核对说明']];
raw.getRange('B6').values=[['重复凭证保留但只记一次；未放行不扣账；缺少金额依据时余额为空。']];
raw.getRange('B7:M7').values=[['日期','客户','币种','业务类型','凭证号','关联订单','入账金额','出库货值','转出金额','计入状态','滚动余额','原始备注']];
raw.getRange(`B8:M${last}`).values=data.rows.map(r=>[new Date(r.date+'T00:00:00Z'),r.customer,r.currency,r.type,r.document,r.ref,r.credit,r.out,r.transfer_out,null,null,r.note]);
for(let n=8;n<=last;n++){
 const dupe=`COUNTIFS($C$8:C${n},C${n},$D$8:D${n},D${n},$F$8:F${n},F${n})>1`;
 const missing=`OR(AND(OR(E${n}="期初",E${n}="预付款",E${n}="转入"),COUNT(H${n})=0),AND(E${n}="出库",COUNT(I${n})=0),AND(E${n}="转出",COUNT(J${n})=0))`;
 const pair=`AND(COUNTIFS($F$8:$F$${last},F${n},$E$8:$E$${last},"转入")=1,COUNTIFS($F$8:$F$${last},F${n},$E$8:$E$${last},"转出")=1,SUMIFS($H$8:$H$${last},$F$8:$F$${last},F${n},$D$8:$D$${last},D${n},$E$8:$E$${last},"转入")=SUMIFS($J$8:$J$${last},$F$8:$F$${last},F${n},$D$8:$D$${last},D${n},$E$8:$E$${last},"转出"))`;
 const ids=`COUNTIFS($C$8:$C$${last},C${n},$D$8:$D$${last},D${n},$F$8:$F$${last},F${n})`;
 const same=col=>`COUNTIFS($C$8:$C$${last},C${n},$D$8:$D$${last},D${n},$F$8:$F$${last},F${n},$E$8:$E$${last},E${n},$B$8:$B$${last},B${n},$${col}$8:$${col}$${last},${col}${n})`;
 const conflict=`${ids}<>IF(E${n}="出库",${same('I')},IF(E${n}="转出",${same('J')},${same('H')}))`;
 raw.getRange(`K${n}`).formulas=[[`=IF(B${n}>DATE(2026,12,2),"截止日之后",IF(AND(E${n}<>"期初",B${n}<=DATE(2026,11,30)),"期初已覆盖",IF(E${n}="装车待放行","暂不扣账",IF(${missing},"缺少金额依据",IF(${conflict},"凭证冲突",IF(${dupe},"重复凭证",IF(AND(OR(E${n}="转入",E${n}="转出"),NOT(${pair})),"转账待核对","计入")))))))`]];
 const sum=c=>`SUMIFS($${c}$8:${c}${n},$C$8:C${n},C${n},$D$8:D${n},D${n},$K$8:K${n},"计入")`;
 raw.getRange(`L${n}`).formulas=[[`=IF(SUM(COUNTIFS($C$8:C${n},C${n},$D$8:D${n},D${n},$K$8:K${n},"缺少金额依据"),COUNTIFS($C$8:C${n},C${n},$D$8:D${n},D${n},$K$8:K${n},"转账待核对"),COUNTIFS($C$8:C${n},C${n},$D$8:D${n},D${n},$K$8:K${n},"凭证冲突"))>0,"",${sum('H')}-${sum('I')}-${sum('J')})`]];
}
for(let i=0;i<data.accounts.length;i++){
 const a=data.accounts[i],n=i+8;summary.getRange(`B${n}:C${n}`).values=[[a.customer,a.currency]];
 const total=(col,kind)=>`SUMIFS(${range(col)},${range('C')},B${n},${range('D')},C${n},${range('E')},"${kind}",${range('K')},"计入")`;
 summary.getRange(`D${n}:H${n}`).formulas=[[`=${total('H','期初')}`,`=${total('H','预付款')}`,`=${total('H','转入')}`,`=${total('J','转出')}`,`=${total('I','出库')}`]];
 const missing=`SUM(COUNTIFS(${range('C')},B${n},${range('D')},C${n},${range('K')},"缺少金额依据"),COUNTIFS(${range('C')},B${n},${range('D')},C${n},${range('K')},"转账待核对"),COUNTIFS(${range('C')},B${n},${range('D')},C${n},${range('K')},"凭证冲突"))`;
 summary.getRange(`H${n}`).formulas=[[`=IF(COUNTIFS(${range('C')},B${n},${range('D')},C${n},${range('E')},"出库",${range('K')},"缺少金额依据")>0,"",${total('I','出库')})`]];
 summary.getRange(`I${n}`).formulas=[[`=IF(${missing}>0,"",SUM(D${n}:F${n})-SUM(G${n}:H${n}))`]];
 summary.getRange(`J${n}`).formulas=[[`=IF(${missing}>0,"待补金额或转账依据","依据齐全")`]];
}
summary.getRange('B1:B16').format.columnWidth=47;summary.getRange('C1:C16').format.columnWidth=10;summary.getRange('D1:I16').format.columnWidth=19;summary.getRange('J1:J16').format.columnWidth=28;
raw.getRange(`B1:B${last}`).format.columnWidth=15;raw.getRange(`C1:C${last}`).format.columnWidth=47;raw.getRange(`D1:D${last}`).format.columnWidth=9;raw.getRange(`E1:G${last}`).format.columnWidth=22;raw.getRange(`H1:L${last}`).format.columnWidth=21;raw.getRange(`M1:M${last}`).format.columnWidth=82;
raw.getRange(`B8:B${last}`).setNumberFormat('yyyy-mm-dd');for(const [s,r] of [[summary,'D8:I13'],[raw,`H8:J${last}`],[raw,`L8:L${last}`]]){s.getRange(r).setNumberFormat('#,##0.00;[Red](#,##0.00);0.00');s.getRange(r).format.horizontalAlignment='right';}
raw.getRange(`H8:J${last}`).format.fill='#fff7de';summary.getRange('I8:I13').format.font={bold:true};
raw.getRange(`K8:K${last}`).conditionalFormats.add('containsText',{text:'缺少',format:{fill:'#f7e9dd',font:{color:'#774621'}}});
summary.getRange('J8:J13').conditionalFormats.add('containsText',{text:'待补',format:{fill:'#f7e9dd',font:{color:'#774621'}}});
raw.freezePanes.freezeRows(7);raw.freezePanes.freezeColumns(4);
wb.recalculate();console.log((await wb.inspect({kind:'region',sheetId:'客户余额',range:'B7:J13',maxChars:2200,tableMaxRows:7,tableMaxCols:9})).ndjson);
for(const [i,a] of data.accounts.entries()){
 const n=i+8,value=summary.getRange(`I${n}`).values[0][0];if(a.balance===null?value!==''&&value!==null:Number(value)!==Number(a.balance))throw Error(`Balance mismatch ${n}: ${value} / ${a.balance}`);
}
const before=summary.getRange('I8').values[0][0];raw.getRange('H9').values=[[13000000]];wb.recalculate();if(summary.getRange('I8').values[0][0]!==''&&summary.getRange('I8').values[0][0]!==null)throw Error('Conflicting duplicate must withhold balance');raw.getRange('H10').values=[[13000000]];wb.recalculate();if(Number(summary.getRange('I8').values[0][0])!==8000000)throw Error('Receipt edit did not flow through');raw.getRange('H9:H10').values=[[12000000],[12000000]];
raw.getRange('I25').values=[[0]];wb.recalculate();if(Number(summary.getRange('I12').values[0][0])!==7400000)throw Error('Explicit zero must be usable');raw.getRange('I25').values=[[null]];wb.recalculate();
if(summary.getRange('I8').values[0][0]!==before)throw Error('Restore failed');
await (await SpreadsheetFile.exportXlsx(wb)).save(path.join(repo,'samples',data.source_name));
for(const [sheetName,range,file] of [['客户余额','B2:J13','balance-summary.png'],['预转入账单','B7:L12','balance-ledger.png']]){const shot=await wb.render({sheetName,range,format:'png',scale:1.3});await fs.writeFile(path.join(repo,'build',file),new Uint8Array(await shot.arrayBuffer()));}
console.log('Balance workbook exported and recalculation checked');
