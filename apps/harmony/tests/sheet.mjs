import { execFileSync } from 'node:child_process'

const alterSheet = String.raw`
import io,sys,openpyxl
wb = openpyxl.load_workbook(io.BytesIO(sys.stdin.buffer.read()))
ws = wb.active
assert ws.max_row > 1
if sys.argv[1] in ('products','parties'):
    ws.delete_rows(3,ws.max_row)
    if sys.argv[1]=='products':
        for i in range(1,501):
            ws.append([f'HM{i:04}','鸿蒙测试商品'+str(i),None,'测试组',None,'盒',str(7900000000000+i),2,3,4])
    else:
        ws.append(['鸿蒙导入单位','测试联系人'])
    wb.save(sys.stdout.buffer)
else:
    print(ws.max_row)
`
export function excel(input,action) {
  return execFileSync(process.env.ERP_PYTHON || 'python3',['-c',alterSheet,action],{input,timeout:30000})
}
