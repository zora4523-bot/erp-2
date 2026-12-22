"""Map the reference inventory to the ERP 2 feature vocabulary. No third-party code or UI is copied."""
import argparse
import csv
import io
import re
import hashlib
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'docs/static/harmony'
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('source', type=Path, nargs='?', help='Folder with the original eight CSVs and requirements Markdown')
parser.add_argument('--check', action='store_true', help='Compare inputs to delivered files without writing')
args = parser.parse_args()
if not __debug__ or (not args.source and not args.check):
    parser.error('Enable assertions and provide a baseline directory, or use --check')
SRC = args.source
SOURCES = []
pending = {}


def matrix_page(rows):
    assert [r[0] for r in rows]==[f'F{i:02d}' for i in range(1,56)]
    relations = Counter(r[3] for r in rows)
    assert set(relations)=={'对应','部分','缺项'}
    total = f"共 55 组，其中 {relations['对应']} 组有对应业务，{relations['部分']} 组部分对应，{relations['缺项']} 组在 ERP 2 主线中缺项。"
    dest = ROOT / 'docs/content/decisions/harmony-matrix.md'
    page = dest.read_text(encoding='utf-8')
    # Only the data rows and aggregate count are generated. Keep the independent integration section and review notes.
    assert page.count('## 主版业务映射') == 1 and page.count('## 审核与过账') == 1
    assert '## 扩展联调版的增量' in page and '[打开可筛选的 23 张对照表]' in page
    first, body = page.split('## 主版业务映射')
    table, last = body.split('## 审核与过账')
    summary,changes = re.subn(r'(?m)^共 55 组，其中 [0-9]+ 组有对应业务，[0-9]+ 组部分对应，[0-9]+ 组在 ERP 2 主线中缺项。',total,first)
    assert changes == 1
    values = [f'| {key} | {title} | {relation} | {route} | {note}'+(f'（{gate}）' if gate != '无' else '')+' |'
              for key,title,_,relation,route,gate,note in rows]
    assert all(line.count('|')==6 for line in values)
    table,changes = re.subn(r'(?m)^(?:\| F[0-9]{2} \| [^\n]*\|\n){55}',lambda _: '\n'.join(values)+'\n',table)
    assert changes==1
    pending[dest]=(summary+'## 主版业务映射'+table+'## 审核与过账'+last).encode('utf-8')


def finish():
    for file,expected in pending.items():
        if not file.exists() or expected != file.read_bytes():
            if args.check:
                raise SystemExit(f'Out of date: {file.name}')
            file.write_bytes(expected)
    print('PASS matrix',len(pending),'files, 55 primary rows and integration section')


if SRC is None:
    with (OUT/'functions.csv').open(encoding='utf-8-sig',newline='') as stream:
        matrix_page(list(csv.reader(stream))[1:])
    finish()
    raise SystemExit(0)


def source(name, count):
    path = SRC / (name + '.csv')
    with path.open(encoding='utf-8-sig', newline='') as f:
        items = list(csv.reader(f))[1:]
    assert len(items) == count, (name, len(items))
    SOURCES.append([name, count, hashlib.sha256(path.read_bytes()).hexdigest()])
    return items


def table(name, cols, rows):
    stream = io.StringIO(newline='')
    csv.writer(stream,lineterminator='\n').writerows([cols, *rows])
    pending[OUT/(name+'.csv')] = stream.getvalue().encode('utf-8-sig')
    print(name, len(rows))


# Each line explicitly names the nearest actual feature, the gate, and the material difference.
# No result means end-to-end acceptance until supported by the testing report.
FEATURES = """
01|部分|/|本人和仓库范围、成本|今日和当月、待办、资产、趋势。没有样本的布局编辑器
02|对应|/more|按岗位裁剪|ArkUI 标签和 React 分组，窄屏入口随权限调整
03|部分|/（登录）、/choose|本人、邀请、厂商|口令、注册、加入、改密和可选生物识别。没有第三方扫码登录
04|部分|/、/more|本人当前企业|待办与授权后通知。没有任意网页、文章与视频教程
05|部分|/parties/customer|customer.edit、本人范围|客户档案、地址、业务员、账期往来。无多地址簿和客户分类树
06|缺项|无|无|预收款不代表会员储值，主线没有积分或充值账
07|部分|/parties/supplier|supplier.edit、成本|供应商资料和应付，无独立供应商分类
08|部分|/settings、/choose|setting.edit、仓库范围|企业与仓库管理。样本门店与 ERP 企业不是同一层
09|部分|/members|member.edit、授权上限|业务员取自员工，无单独业务员名册
10|部分|/products|product.edit|编辑商品分类、规格、品牌和单位，无全局属性字典
11|部分|/products|product.edit、成本|商品档案、缩略图、分类、停用与 Excel。无多维属性组合
12|对应|/products|product.edit、成本|基本与大单位换算、价格与条码，按 ERP 校验
13|对应|/products|product.edit、stock.edit、成本|新商品期初库存和成本，按仓登记
14|部分|/docs/:type/new|单据编辑、price.edit|数量、单价、折扣、单位和赠品。无序列号、批次和生产日期模型
15|对应|/docs/sale_order|sale.*|定金、分次履约、原单追踪、终止和恢复
16|对应|/docs/sale|sale.*、price.edit、price.low、credit.over|手机明细和宽屏表格共用金额算法，开单可转打印
17|对应|/docs/sale、/doc/:id|sale.view、本人和仓库范围|列表筛选、详情和原单流转
18|对应|/docs/sale_return|sale.*|直接或关联原单退货，服务端限制可退数量
19|缺项|无|无|主线没有 AI 识别和开单服务
20|对应|/docs/purchase_order|buy.*、成本|进货订单、到货转换与追踪
21|对应|/docs/purchase|buy.*、成本|进货、入库、应付和明细
22|对应|/docs/purchase_return|buy.*、成本|进货退货和关联数量约束
23|部分|/cash、/doc/:id|cash.edit、单据编辑|其他费用和支出分类，不支持样本的单据支出子账
24|对应|/stock、/stock/moves|stock.view、成本、仓库范围|仓库分布、出入明细、金额按成本权限裁剪
25|部分|/stock|stock.view|库存下限和不足，无保质期与批次预警
26|缺项|无|无|无序列号台账或追踪接口
27|对应|/docs/stock_in、/docs/stock_out|stock.*|其他入库和其他出库，原因与作废依 ERP
28|对应|/docs/transfer|stock.*、仓库范围|调入调出同单，按仓库授权
29|部分|/docs/count|stock.*、仓库范围|整仓载入、边卖边盘、扫描累加和换算。无批次或串码盘点
30|缺项|无|无|缺少物料清单和组拆成本规则
31|部分|/products、/stock、/docs/:type/new|目标页面权限|系统扫码、手工和键盘型扫码枪，不接厂商 Android 广播
32|对应|/funds|cash.view、setting.edit|账户、余额和收支流水，调整另需 cash.edit
33|对应|/cash|cash.view、cash.edit|收款、退款、优惠和预收。手动或自动核销，页面可分至四个不同账户
34|对应|/cash|cash.view、cash.edit、成本|付款、供应商退款、优惠和预付。支持多账户、指定或自动分配
35|部分|/parties/customer、/party/:id|sale.view 或 cash.view、本人范围|应收、往来明细与可打印对账单，无外部电子账单链接
36|部分|/parties/supplier、/party/:id|buy.view 或 cash.view 且可见成本|应付、往来明细与打印，无外部电子账单链接
37|部分|/print/statement/:id|继承对账可见性|自选期间、工作簿与打印。无自动账期和消息发送
38|对应|/cash|cash.edit、供应商另需成本|在原款上分配、核销和撤销，非独立审批单
39|对应|/cash|cash.edit|其他收入、其他支出和项目维护
40|对应|/reports/sales|report.view、成本|按商品和仓库过滤汇总销售毛利
41|部分|/reports/sales、/reports/profit|report.view、成本|有客户分析和全企业经营利润，无单独按单利润排行
42|部分|/reports/purchases、/docs/purchase|report.view、成本|商品、供应商、仓库等分组，逐单在进货详情
43|部分|/、/reports/sales|report.view、本人范围|首页热销、业务员汇总，无独立绩效考核体系
44|部分|/doc/:id、/print/doc/:id|单据查看、可见范围|保存后详情、复制、转单和打印，不生成公开分享链接
45|部分|/settings、/print/doc/:id|setting.edit、单据查看|打印抬头、地址、电话和页脚，无合同与分享图片生成
46|部分|/print/doc/:id|单据查看|A4、三联与 58/80 mm 小票，价格和欠款显示按权限。无标签模板
47|部分|/print/doc/:id|系统打印、蓝牙按需授权|系统任务和已配对经典 SPP 小票，未接通用 BLE 特征协议
48|缺项|无|无|无云打印盒子配对、凭据与服务
49|缺项|无|无|无商品标签模板或打印协议
50|部分|/settings|setting.edit|审核、负库存、价格记忆、结账、打印。无样本字段编辑器
51|部分|/logs|log.view|服务器统一编号，保留操作日志，无编号规则编辑
52|对应|/members|member.edit、不得提权|七类角色、21 项权限，按 ERP 服务端模型设置
53|部分|/members|member.edit、不得提权|支持本人、仓库和成本范围，无客户、职员、账户逐对象 ACL
54|缺项|无|无|主线不提供用户端清库初始化
55|缺项|无|无|厂商管理仅维护企业和账号，不能映射 ROOT 权限
"""


def parse(text):
    rows = [line.split('|') for line in text.strip().splitlines()]
    result = {int(k): rest for k, *rest in rows}
    assert len(result) == len(rows)
    return result


features = parse(FEATURES)
assert set(features) == set(range(1, 56))
groups = source('业务功能总表', 55)
pages = source('移动端页面核对', 190)
actions = source('安卓权限与操作条件', 202)
forms = source('单据权限矩阵', 16)
android = source('安卓系统权限声明', 45)
ios = source('iOS系统权限声明', 12)
differences = source('移动端平台差异', 9)
comparison = source('三端架构对照', 11)
rules = SRC / '业务流程与规则.md'
SOURCES.append(['业务流程与规则', 'Markdown', hashlib.sha256(rules.read_bytes()).hexdigest()])
for rows, prefix, width in [(groups,'F',2),(pages,'P',3),(actions,'A',3),(android,'M',3),(ios,'I',3),(differences,'B',2)]:
    assert sorted(r[0] for r in rows) == [f'{prefix}{i:0{width}d}' for i in range(1,len(rows)+1)]
frequencies = Counter(r[2] for r in pages)
assert all(frequencies[r[0]] == int(r[4]) for r in groups)
matrix = [[r[0],r[2],r[5],*features[int(r[0][1:])]] for r in groups]
table('functions', ['组','参考功能','参考页','关系','鸿蒙入口','ERP 判断','落点及差异'], matrix)
unmatched = {19,20,30,31,32,47,48,56,65,66,67,68,78,79,90,92,93,96,97,103,104,135,137,138,144,146,
             151,152,153,154,157,158,159,160,170,172,173,178,179,180,181,184,185}
direct = {1,11,12,15,16,53,54,55,63,64,75,76,77,80,81,117,118,119,110,111,112,128,132,136,139,
          140,141,155,156,166,169,171,182,186}
page_table = []
for key, name, f, *rest in pages:
    match, route, gate, note = features[int(f[1:])]
    idx = int(key[1:])
    if idx in unmatched:
        match, route, gate = '缺项', '无同名独立功能', '无独立授权'
    elif idx in direct:
        match = '对应'
    page_table.append([key,name,f,match,route,gate,note])
table('pages',['页','参考入口','组','关系','同组 ERP 落点','权限','组内边界'],page_table)

# ERP goods documents and cash movements have different life cycles.
objects = {
    '销售预定':('sale_order','sale'), '销售单':('sale','sale'), '销售退货':('sale_return','sale'),
    '进货预定':('purchase_order','buy'), '进货单':('purchase','buy'), '进货退货':('purchase_return','buy'),
    '其他入库':('stock_in','stock'), '其他出库':('stock_out','stock'), '调拨单':('transfer','stock'),
    '盘点':('count','stock'), '收款单':('receive','cash'), '付款单':('pay','cash'),
    '核销单':('settle / release','cash'), '其他收入':('income','cash'), '其他支出':('expense','cash')
}


def auth_doc(obj):
    if obj not in objects:
        return ['无此业务'] * 7
    name, kind = objects[obj]
    if kind == 'cash':
        extra = '，供应商款须成本' if obj in ('付款单','核销单') else ''
        return [name,'cash.view'+extra,'cash.edit'+extra,'原款核销 / 撤销' if obj=='核销单' else '原款作废后重开',
                '撤销分配' if obj=='核销单' else 'cash.edit 作废','无独立审核','登记即生效，不套用货单规则']
    return [name,kind+'.view',kind+'.edit',kind+'.edit 且草稿版本相符',
            '作废需编辑，已审核另需审核',kind+'.edit 并校验 '+kind+'.approve',
            '自动生效可凭编辑审核，反审始终要审核权。校验本人、仓库、结账日期和单据关联']


doc_rows = [[r[0],r[11],*auth_doc(r[0])] for r in forms] + [['盘点','A124–A126',*auth_doc('盘点')]]
table('documents',['参考对象','规则','ERP 类型','查看','新建','修改','删除对应动作','审核权限','关键差异'],doc_rows)

SPECIAL = """
113|资金|cash.edit，收款直接生效
114|资金|cash.edit 和成本，付款直接生效
115|销售订单|sale.view 及 sale.edit，可转换的已审核订单
116|销售订单|sale.view、本人和仓库范围，详情查看转单
117|进货订单|buy.view、buy.edit、本人和仓库范围
118|客户收款|cash.edit，核对客户、原单和账户
119|供应商付款|cash.edit 且有成本权限
120|无|仅有同类复制，无销售复制到进货
121|无|仅有同类复制，无进货复制到销售
122|销售退货|sale.view 和 sale.edit，核对可退余量
123|进货退货|buy.view 和 buy.edit，核对可退余量
124|盘点|stock.view 和仓库范围
125|盘点|stock.edit，当前仓库可用
126|盘点|编辑、审核与作废走盘点单权限，无直接删库存
127|库存|通过 stock.edit 开具出入库或盘点单，不能直接改余额
128|库存|stock.view 和仓库范围
129|库存|stock.view，按商品库存下限筛选
130|无|无保质期台账
131|无|无批次台账
132|无|无序列号台账
133|资料|按对象取 product.edit、customer.edit、supplier.edit 或 setting.edit
134|资料|按对象授权并检查版本、范围
135|资料|在用资料停用，禁止硬删除已挂账对象
136|商品分类|product.edit，品牌和规格在商品内维护
137|商品分类|product.edit，无通用辅助资料编辑器
138|商品分类|product.edit，已使用分类受引用约束
139|客户|customer.edit，额度有 credit.over 检查
140|客户|customer.edit，本人范围和版本
141|客户|customer.edit 只允许停用，保留往来
142|客户|customer.edit 可填地址，无单独地址簿
143|客户|customer.edit 可清空地址，无独立删除
144|资金项目|cash.edit 仅维护其他收支分类
145|资金项目|cash.edit 仅维护其他收支分类
146|资金项目|通过 cash.edit 停用，不删凭据
147|资料|按具体对象检查编辑权限，默认仓和默认账户有额外约束
148|无|有新增商品自动编号，无批量条码生成与零库存停用
149|资金|cash.view 看余额，选择器可只返回基本字段
150|资金|cash.view，范围与金额按服务端返回
151|应收|sale.view 或 cash.view，本人范围
152|应收|原单另查 sale.view、本人和仓库
153|应付|成本且具 buy.view 或 cash.view
154|应付|原单另查 buy.view、本人和仓库
155|销售|sale.view，明细在原单，统计另要 report.view
156|进货|buy.view，明细价格依成本裁剪
157|销售订单|sale.view，详情与关联记录
158|进货订单|buy.view，详情与关联记录
159|销售统计|report.view，毛利还需成本
160|经营利润|企业口径需 report.view、成本和全范围，无按单利润排行
161|销售统计|report.view，按客户分组，毛利还需成本
162|进货统计|report.view 和成本
163|进货|buy.view 看详情，无独立按单统计页
164|首页|按有权销售数据展示热销，统计另需 report.view
165|销售统计|report.view，按业务员汇总
166|首页|sale.view，毛利按成本与本人范围裁剪
167|首页|资金与库存指标分别裁剪，库存金额需成本
168|价格|see_cost 与业务权限共同控制进价、成本和利润
169|价格|按商品与销售权限读取，成交价受服务端规则约束
170|价格|price.edit，低于最低价另校验 price.low
171|员工|权限逐项设置，不能越过授权人范围
172|设置|setting.edit 控制本企业参数，无独立店铺管理
173|员工|member.edit 可加员工，无新建门店入口
174|员工|member.edit，非管理员员工列表不含权限明细
175|员工|member.edit 及授权人自身范围
176|无|由 engine.next_no 生成，无可编辑规则
177|无|无清库入口
178|企业|已加入的企业可选择，不能用门店编号选库
179|客户|按本人和业务员范围，无逐客户对象白名单
180|供应商|依业务权限和成本，无逐供应商对象白名单
181|仓库|member.edit 与授权上限，可选全部或特定仓库
182|员工|own_only 控制经手范围，无逐职员可见名单
183|资金|cash.view 和成本约束，无逐资金账户白名单
184|调拨|来源仓库与可见仓库按服务器校验
185|员工|member.edit，授予管理员还需满足授权上限
186|员工|member.edit，sales 默认仅本人且隐藏成本
187|无|无超级销售员角色，可在授权上限内配置销售员
188|无|按权限动态生成，无个人快捷项恢复
189|无|无编辑常用项界面
190|无|无首页模块开关
191|首页|sale.view，毛利与资产按成本和范围裁剪
192|无|预收余额抵扣与会员储值是两套业务
193|员工|member.edit，角色和权限项由 /members 返回
194|员工|按角色预设和逐项选择，无样本分组联动
195|员工|member.edit，服务端拒绝越权授予
196|员工|member.edit，仅有仓库、本人与成本维度
197|员工|全仓与业务范围须在本人授权上限内
198|员工|member.edit，服务端再次检查授权上限
199|员工|member.edit，限席位，新手机号要设初始密码
200|员工|member.edit，业务员来自员工
201|员工|member.edit，停用保留历史，老板保护
202|无|无字段名和显示开关编辑器
"""
extra = parse(SPECIAL)
assert set(extra) == set(range(113,203))
action_table = []
for key, _, obj, operation, _, links, *_ in actions:
    n = int(key[1:])
    if n <= 112:
        assert forms[(n-1)//7][0] == obj
        detail = auth_doc(obj)
        pos = (n-1) % 7
        entry = detail[0]
        grant = detail[[1,2,3,4,5,5,6][pos]]
        if obj in objects and objects[obj][1] != 'cash':
            kind = objects[obj][1]
            if pos in [4,6]:
                grant = kind + '.edit 且有 ' + kind + '.approve 或在自动生效下凭编辑权'
            if pos == 5:
                grant = kind + '.edit 且有 ' + kind + '.approve，校验关联和结账'
        elif obj in objects and pos == 6:
            grant = detail[2] + '，按资金动作生效'
    else:
        entry, grant = extra[n]
    action_table.append([key, obj, operation, links, entry, grant])
table('actions',['条件','参考对象','参考动作','关联页','ERP 对象','实际边界'],action_table)

MOBILE = """
1|键盘型扫码枪或系统扫码|不注册 Android 专用广播，机型适配需厂商资料
2|经典 SPP|已配对设备由人选，不代开蓝牙或配对
3|系统打印或 SPP|不猜测 BLE GATT 服务和标签语言
4|本地单据与对账打印|无小程序 AppID、SDK 和电子单分享服务
5|Scan Kit、CameraPicker|系统受控选择，取消可手工输入
6|PhotoViewPicker 和文档选择器|单图压缩上传，工作簿由用户选择目标，不请求全盘读写
7|通知和 WorkScheduler|本机按条件比对待办，无厂商远程推送服务
8|服务端权限与范围|岗位、本人、成本、仓库与企业作用域
9|Stage、ArkTS、ArkWeb|随 HAP 分发本地业务页和原生壳，接口版本独立检查
"""
mp = parse(MOBILE)
table('platforms',['差异','参考功能','涉及页面','鸿蒙实现','边界'],[[k,title,p,*mp[int(k[1:])]] for k,title,p,*_ in differences])

permissions = []
for k,_,what,*_ in android:
    n = int(k[1:])
    reason = 'ERP 2 不使用此系统能力或第三方 SDK，未声明'
    if n in (1,3,7,9,44):
        reason = '受控图片和文档选择器，只处理用户选择的 URI'
    if n in (2,6,19,20,21,22,23):
        reason = '不读取手机状态、硬件标识、定位、应用或任务清单'
    if n in (4,24,36,41):
        reason = 'RCP 返回错误，按幂等性决定重试，不变更系统网络'
    if n == 5:
        reason = 'INTERNET，仅原生 RCP 固定服务根，ArkWeb 禁网'
    if n in (10,11,14,15,16,17,25,26,27,28,37,38):
        reason = '系统通知需用户同意，后台任务比对匿名数量，不接第三方推送或专有角标'
    if n in (12,42):
        reason = 'Scan Kit 与 CameraPicker 系统界面，不申请自主摄像头访问'
    if n in (29,32):
        reason = 'ACCESS_BLUETOOTH 仅在用户发起蓝牙小票时申请'
    if n in (30,31,33,34):
        reason = '仅用已配对设备，不广播、扫周边、配对或使用特权'
    if n in (39,40):
        reason = '版本门禁提示通过正规渠道升级，无应用安装权限'
    permissions.append([k,what,reason])
for k,what,*_ in ios:
    n = int(k[1:])
    reason = '不需要定位、麦克风、运动或广告追踪，未声明'
    if n == 1:
        reason = 'Scan Kit 和 CameraPicker 交给系统界面'
    if n in (2,3):
        reason = 'PhotoViewPicker 选定图片，文档保存用系统选择器'
    if n in (4,5):
        reason = 'ACCESS_BLUETOOTH，经典配对设备直打，另支持 PRINT 系统打印'
    permissions.append([k,what,reason])
table('permissions',['参考编号','用途','鸿蒙处理'],permissions)
ARCH = [
    '工程 main 与已核对的移动分支，样本只作查漏',
    'Stage 单 entry HAP，phone 和 tablet',
    'ArkTS 与随包脚本，无自带原生二进制库。模拟器 x86_64 与 ARM 真机验收分开',
    'ArkUI、ArkWeb、系统 RCP',
    '原生底栏、HTML 表单和 React 宽窄布局',
    'ArkTS 管凭据与设备，FastAPI 管规则与事务',
    '内存路由与单入口，厂商与企业隔离',
    '随包编译主线页面，按业务语义核对原样本',
    '模块清单、运行时授权、服务端权限和数据库 RLS',
    '选择器、系统扫码、经典 SPP 与系统打印，蓝牙需真机',
    '同 API、同权限与金额算法，只有已运行用例可称通过'
]
table('architecture',['三端对照项','鸿蒙处理'],[[r[0],a] for r,a in zip(comparison,ARCH)])
table('sources',['输入表','数据行数','SHA256'],SOURCES)
matrix_page(matrix)
finish()
