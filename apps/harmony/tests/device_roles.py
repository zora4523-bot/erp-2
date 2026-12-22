"""Compare the real HAP's accessible menu and native tab titles against menus.csv, on synthetic accounts."""
import argparse
import csv
import http.client
import json
from pathlib import Path
import re
import secrets
import time

from device import DOCS, PAGES, Driver

TABS = {'home':'首页','docs':'单据','create':'开单','stock':'库存','more':'更多','products':'商品','cash':'资金'}
ROLES = ('owner','admin','manager','sales','buyer','keeper','finance')
SHOP = '鸿蒙七岗实测'


def route(tag):
    if tag in DOCS:
        return '/docs/' + tag
    if tag in ('customer','supplier'):
        return '/parties/' + tag
    if tag == 'returns':
        return '/retail/returns'
    if tag == 'transfers':
        return '/funds/transfers'
    if tag in ('sales','purchases','profit','flow','orders','compare','commission','inventory'):
        return '/reports/' + tag
    return '/' + tag


def request(path, data, token='', company=0, method='POST'):
    conn = http.client.HTTPConnection('127.0.0.1', 18084, timeout=20)
    headers = {'x-erp':'1','x-erp-app':'1','x-erp-platform':'harmony','x-erp-version':'1.0.0',
               'content-type':'application/json'}
    if token:
        headers['authorization'] = 'Bearer ' + token
    if company:
        headers['x-erp-company'] = str(company)
    try:
        conn.request('GET' if data is None else method, '/api/' + path, headers=headers,
                     body=None if data is None else json.dumps(data).encode())
        res = conn.getresponse()
        if res.status != 200 or res.getheader('X-ERP-Fixture') != 'harmony-disposable':
            raise RuntimeError('Disposable API unavailable at ' + path + ', status ' + str(res.status))
        return json.load(res)
    finally:
        conn.close()


def fixture_vendor():
    # Only the dedicated fixture's public vendor creates test companies. Do not retain login data.
    source = (Path(__file__).resolve().parents[2] / 'server/erp/demo.py').read_text(encoding='utf-8')
    phone = re.search(r"VALUES \('(\d+)', '[^']+', \$1, true\)",source)[1]
    password = re.search(r'await create_company\("\d+", "([A-Za-z0-9]+)"',source)[1]
    return request('login',dict(phone=phone,password=password))['token']


def seed():
    users = {role:dict(phone='15'+str(secrets.randbelow(10**9)).zfill(9),password='E'+secrets.token_hex(7))
             for role in ROLES}
    admin = fixture_vendor()
    try:
        request('vendor/companies',dict(**users['owner'],name=SHOP,owner='测试主管',seats=12,expires='2099-12-31'),admin)
    finally:
        request('logout',{},admin)
    token = request('login',users['owner'])['token']
    try:
        company = request('me',None,token)['company']
        assert company['name'] == SHOP
        for role in ROLES[1:]:
            request('members',dict(**users[role],name='测试'+role,role=role),token,company['id'])
    finally:
        request('logout',{},token)
    return users


def check(driver, matrix, users, roles):
    labels = {label:route(tag) for label, tag in PAGES}
    results = {}
    for role in roles:
        driver.sign_in(**users[role],company=SHOP)
        driver.wait('更多','Text')
        tabs = [label for label, kind, _ in driver.nodes if kind == 'Text' and label in TABS.values()]
        assert tabs == [TABS[key] for key in matrix[role][4].split()], (role,'tabs',tabs)
        driver.menu()
        driver.record(role+'-menu','更多')
        found = set()
        for _ in range(12):
            found.update(labels[label] for label, kind, _ in driver.nodes if kind == 'link' and label in labels)
            box = driver.find('退出登录','button')
            if box and box[3] - box[1] >= 50:
                break
            l,t,r,b = driver.area
            x = (l+r)//2
            driver.action(f'swipe {x} {t+(b-t)*3//4} {x} {t+(b-t)//3} 1200')
            time.sleep(0.45)
            driver.refresh()
        required = set(matrix[role][5].split())
        if found != required:
            raise RuntimeError(f'{role} menu, missing {sorted(required-found)}, unexpected {sorted(found-required)}')
        driver.record(role+'-end','退出登录')
        driver.logout()
        results[role] = dict(tabs=tabs,links=sorted(found),logout=True)
        (driver.out / 'menus.json').write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print('PASS',role,len(tabs),'native tabs',len(found),'business menu links',flush=True)
    driver.save(True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--hdc', default='hdc')
    parser.add_argument('--target', required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--matrix',type=Path,required=True)
    parser.add_argument('--screens',action='store_true')
    parser.add_argument('--only',nargs='+',choices=ROLES)
    args = parser.parse_args()
    if not __debug__ or not re.fullmatch(r'127\.0\.0\.1:\d+',args.target):
        parser.error('Use an isolated local emulator and enable assertions')
    with args.matrix.open(encoding='utf-8-sig',newline='') as src:
        rows = list(csv.reader(src))[1:]
    matrix = {row[1]:row for row in rows}
    assert set(matrix) == set(ROLES) and len(rows) == len(ROLES)
    driver = Driver(args)
    driver.prepare()
    driver.wait('注册试用','button')
    check(driver,matrix,seed(),args.only or ROLES)


if __name__ == '__main__':
    main()
