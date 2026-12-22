"""Export de-identified, cross-checked results of the three disposable lab suites for OINK."""
import ast
import csv
import json
from pathlib import Path
import re
import sys

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parents[1]
OUT = ROOT / 'docs/static/harmony'
SOURCE = Path(sys.argv[1])
if not __debug__:
    raise SystemExit('Assertions required')


def load(name):
    return json.loads((SOURCE / (name + '.json')).read_text(encoding='utf-8'))


def export(name, columns, rows):
    OUT.mkdir(exist_ok=True, parents=True)
    with (OUT / (name + '.csv')).open('w', encoding='utf-8-sig', newline='') as file:
        csv.writer(file, lineterminator='\n').writerows([columns, *rows])
    print(name, len(rows))


browser, api, data = [load(name) for name in ('browser', 'integration', 'roles')]
assert browser['failures'] == [] and browser['routeTemplates']
routes = re.findall(r'''<Route (?:index|path="(/[^"]*)")''', (ROOT / 'apps/web/src/main.tsx').read_text(encoding='utf-8'))
assert set(browser['routeTemplates']) == {r or '/' for r in routes}
visited = browser['routes']
assert len(visited) == len(set(visited))
route_rows = []
for route in [*browser['routeTemplates'], '/choose']:
    matches = [path for path in visited if re.fullmatch(re.sub(r':\w+', '[^/]+', route), path)]
    assert matches, route
    for path in matches:
        assert re.fullmatch(r'[/a-z0-9_:\-]+', path)
        route_rows.append([route, path, '选店状态' if route == '/choose' else '路由页面', '浏览器自动检查通过'])
assert len(route_rows) == len(visited)

roles = data['roles']
nav = browser['menuByRole']
rules = ast.parse((ROOT / 'apps/server/erp/rules.py').read_text(encoding='utf-8'))
names = {n.targets[0].id: n.value for n in rules.body if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
perms = ast.literal_eval(names['PERMS'])
labels = {k.value: v.elts[0].value for k, v in zip(names['ROLES'].keys, names['ROLES'].values, strict=True)}
assert set(labels) == set(nav) == set(roles)
perm_rows, menu_rows = [], []
for role, title in labels.items():
    states = roles[role]
    checks = states['checks']
    assert set(perms) == set(checks)
    for code, desc in perms.items():
        row = checks[code]
        status = row['status']
        # This scenario changes a sales price. A buyer has price.edit but cannot create a sale.
        if code == 'price.edit':
            assert (status == 200) == (row['allowed'] and checks['sale.edit']['allowed'])
        else:
            assert row['allowed'] == (status == 200), (role, code)
        assert status in (200,403) or (status == 409 and code == 'price.low')
        note = '销售单改价还要求销售编辑权' if code == 'price.edit' else ('低于最低售价' if status == 409 else '')
        perm_rows.append([title, role, code, desc, '有' if row['allowed'] else '无', status, note])
    menus = nav[role]
    assert set(menus['links']) <= set(visited)
    menu_rows.append([title, role, '可见' if states['cost'] else '不可见', '本人' if states['own'] else '按授权',
                      ' '.join(menus['tabs']), ' '.join(menus['links'])])

spec = json.loads((ROOT / 'docs/static/openapi/app.json').read_text(encoding='utf-8'))
calls = {method.upper() + ' ' + path.removeprefix('/api'): op['summary']
         for path, methods in spec['paths'].items() for method, op in methods.items()
         if method in ('get','put','post','delete','patch','options','head','trace')}
policy = (APP / 'entry/src/main/ets/core/Routes.ets').read_text(encoding='utf-8')
allowed = dict(re.findall(r"'([A-Z]+ /[^']+)': '([a-z]+)\|",policy))
assert set(calls) == set(api['success']) == set(allowed) and len(calls) == api['methods']
assert set(browser['calls']) <= set(calls)
assert set(browser['successful']) == set(calls) - {'GET /health'}
assert set(browser['successful']) <= set(browser['calls'])
api_rows = []
for endpoint, summary in sorted(calls.items()):
    assert api['success'][endpoint] > 0
    api_rows.append([endpoint, summary, allowed[endpoint], api['success'][endpoint],
                     '是' if endpoint in browser['successful'] else '仅服务健康检查'])
export('routes', ['路由模板或状态','实测路径（编号归一化）','类型','检查'], route_rows)
export('roles', ['岗位','标识','权限','含义','默认授权','代表动作 HTTP 结果','补充条件'], perm_rows)
export('menus', ['岗位','标识','成本','数据范围','底栏顺序','更多菜单链接'], menu_rows)
export('endpoints', ['方法与相对路径','功能','通道','集成测试 HTTP 200 次数','界面与设备生命周期回归 HTTP 200'], api_rows)
