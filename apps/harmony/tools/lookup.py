"""Render a self-contained, read-only OINK lookup. Reuses all published, anonymized tables."""
import argparse
import csv
import json
from pathlib import Path

DOCS = Path(__file__).resolve().parents[3] / 'docs'
ROOT = DOCS / 'static/harmony'
TEMPLATE = DOCS / 'assets/harmony-lookup.html'
TARGET = ROOT / 'lookup.html'
SECTIONS = {
    '业务对照': [
        ('functions','功能分组',3,'对照企云记和企云乐的功能，按 ERP 2 已有业务判断。选中组号可查看对应页面。'),
        ('pages','移动页面',3,'按页面编号反查鸿蒙入口、权限与缺项。“关系”沿用该功能组的判定。'),
        ('documents','单据规则',None,'对照 16 类参考单据与盘点。选中规则编号可查看相应操作。'),
        ('actions','操作条件',1,'根据实际动作核对 ERP 类型和权限条件。参考端的权限名称不能直接用于授权。'),
    ],
    '账号与设备': [
        ('roles','岗位权限',0,'默认授权与代表动作分列。一次成功只说明该组条件下可执行，还要核对成本、仓库和本人范围。'),
        ('menus','菜单与底栏',None,'七个默认岗位的实测菜单，自定义授权以实际登录身份为准。'),
        ('permissions','系统权限',None,'参考平台的声明及鸿蒙处理方式。实际申请的权限以 HAP 清单为准。'),
        ('platforms','移动差异',None,'查看不同平台的交互差异、替代路径和待实测边界。'),
        ('architecture','三端架构',None,'对比多端架构和鸿蒙实现。只对已存在于 ERP 2 的能力承诺对齐。'),
    ],
    '工程与验收': [
        ('routes','页面路由',2,'实测的主线路由和选企状态。动态编号已经归一化。'),
        ('parity','同账对照',1,'同一企业、同一岗位的 Web 与鸿蒙浏览器对照。比较可见业务内容和控件，鸿蒙新增项单列。'),
        ('endpoints','接口实测',2,'测试机 2 隔离服务的成功响应次数。界面列包含设备生命周期。健康探针由联调单测覆盖。'),
        ('contracts','接口版本',5,'比较主线、原移动端、后续页面分发分支和本次工程。未合并的分发服务单列。'),
        ('sdk','鸿蒙 API',2,'从测试机 2 的华为 SDK 查证所用重载的引入版本。目标 API 24，兼容下限 API 18。'),
        ('sources','基准资料',None,'对照输入表的行数和摘要。上线前仍须在签名真机和实际硬件上复验。'),
    ],
    '扩展联调 · 54bb35a': [
        ('expanded-functions','功能增量',4,'比较主版与扩展版。部分和缺项以第三方样本为参照。点击组号可回看主版。'),
        ('expanded-contracts','版本增量',2,'同源 150 项，加待办授权两项。相对鸿蒙主版多 71 项。可筛选主版是否有该接口。'),
        ('expanded-operations','接口实测',3,'传输层和界面分别计数。其他端的页面更新检查与上报不向鸿蒙脚本开放。'),
        ('expanded-routes','路由模板',None,'扩展版共 34 个路由模板。动态参数用冒号标出，访问权限由服务端校验。'),
        ('expanded-roles','岗位与拒绝',0,'每个岗位检查 21 项权限、3 个报表和 15 个扩展入口。授权列表示单项授权，实测还受组合条件限制。'),
        ('expanded-menus','菜单与底栏',None,'只适用于扩展版，主版的岗位结果见上方账号与设备。'),
        ('expanded-parity','同账对照',0,'两次独立运行均比较 103 个页面场景。表内为测试机 2 的结果，摘要只覆盖归一化后的可比部分。'),
        ('expanded-sheets','工作簿',None,'23 份模板或导出文件均用工作簿解析程序复读。字节数随数据变化。'),
    ]
}


def generate():
    tables = []
    for section, members in SECTIONS.items():
        for key, title, column, hint in members:
            with (ROOT / (key.replace('expanded-','expanded/')+'.csv')).open(encoding='utf-8-sig', newline='') as stream:
                reader = csv.reader(stream)
                labels, rows = next(reader), list(reader)
            if not rows or any(len(row) != len(labels) for row in rows):
                raise ValueError('Ragged or empty table '+key)
            tables.append(dict(key=key,title=title,section=section,column=column,hint=hint,labels=labels,rows=rows))
    if {table['key'] for table in tables} != {file.relative_to(ROOT).with_suffix('').as_posix().replace('/','-') for file in ROOT.rglob('*.csv')}:
        raise ValueError('Update the index to cover the published tables')
    blob = json.dumps(tables,ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c')
    page = TEMPLATE.read_text(encoding='utf-8')
    page = page.replace('__ERP_LOGO__',(DOCS/'static/favicon.svg').read_text(encoding='utf-8'))
    if page.count('__LOOKUP_TABLES__') != 1:
        raise ValueError('Lookup placeholder missing')
    return page.replace('__LOOKUP_TABLES__',blob).encode()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--check',action='store_true')
    args = parser.parse_args()
    content = generate()
    if args.check:
        if TARGET.read_bytes() != content:
            raise SystemExit('Rebuild the lookup with python3 tools/lookup.py')
    else:
        TARGET.write_bytes(content)
    print('PASS offline lookup',len(list(ROOT.rglob('*.csv'))),'tables',len(content),'bytes')
