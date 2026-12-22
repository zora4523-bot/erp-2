"""Bind the five OINK articles, device evidence and a blank field checklist into a private offline reader."""
import argparse
import csv
from html import escape
from html.parser import HTMLParser
import json
from pathlib import Path
from urllib.parse import urlsplit, unquote

from acceptance import APP, ROOT, digest, package

DOCS=ROOT/'docs'
PAGES={
    '/decisions/harmony/':('plan','架构方案'),
    '/decisions/harmony-matrix/':('matrix','功能与权限'),
    '/docs/harmony/':('guide','开发手册'),
    '/decisions/harmony-review/':('review','Gemini 评审'),
    '/verify/harmony/':('report','验收记录'),
}
CHECKLIST=APP/'review/device-checklist.md'
FILENAME='开始验收.html'


def address(key, href):
    url=urlsplit(href)
    if url.scheme:
        if url.scheme!='https' or url.hostname!='developer.huawei.com':
            raise ValueError('Unexpected external link '+href)
        return href
    if url.netloc or '..' in url.path or url.query:
        raise ValueError(href)
    slug=unquote(url.fragment)
    if not url.path or url.path in PAGES:
        page=PAGES[url.path][0] if url.path else key
        return '#'+page+('/'+slug if slug else '')
    if url.path=='/harmony/lookup.html':
        return '功能与权限对照.html'
    if url.path.startswith('/harmony/') and url.path.endswith(('.csv','.json')):
        return 'docs/static'+url.path
    if url.path.startswith('/') and (DOCS/'public'/url.path.strip('/')/'index.html').is_file():
        return 'http://127.0.0.1:1313'+href
    raise ValueError(href)


class Article(HTMLParser):
    """Keep text, headings and tables. Drop site navigation, copy widgets, scripts and theme styles."""
    def __init__(self, key):
        super().__init__()
        self.key=key
        self.active=False
        self.skip=None
        self.out=[]
        self.ids=[]
        self.allowed={'h1','h2','h3','h4','a','p','strong','em','ul','ol','li','pre','code','br',
                      'table','thead','tbody','th','tr','td','blockquote'}

    def handle_starttag(self, tag, attrs):
        d=dict(attrs)
        cls=d.get('class','').split()
        if 'td-content' in cls:
            self.active=True
        if 'td-page-end' in cls:
            self.active=False
        if not self.active or self.skip:
            return
        if 'visually-hidden' in cls or tag in ('header','button','script','style') or 'td-heading-self-link' in cls:
            self.skip=tag
            return
        if tag not in self.allowed:
            return
        params=''
        if tag in ('h2','h3','h4'):
            section=self.key+'/'+d['id']
            self.ids.append(section)
            params=' id="'+escape(section)+'"'
        if tag=='a':
            link=address(self.key,d['href'])
            params=' href="'+escape(link)+'"'
            if link.startswith('http'):
                params+=' rel="noreferrer noopener" target="_blank"'
                if link.startswith('http:'):
                    params+=' class="local" title="需要本机运行 OINK 文档站"'
        if tag=='table':
            self.out.append('<div class="table" tabindex="0" role="region" aria-label="可横向滚动的表格">')
        if tag=='th':
            params=' scope="col"'
        self.out.append('<'+tag+params+'>')

    def handle_data(self,data):
        if self.active and self.skip is None:
            self.out.append(escape(data,quote=False))

    def handle_endtag(self,tag):
        if not self.active:
            return
        if self.skip:
            if self.skip==tag:
                self.skip=None
            return
        if tag in self.allowed and tag!='br':
            self.out.append('</'+tag+'>')
        if tag=='table':
            self.out.append('</div>')

    def render(self,file):
        self.feed(file.read_text(encoding='utf-8'))
        self.close()
        page=''.join(self.out)
        assert page.count('<h1>')==1 and self.ids and not self.active and len(self.ids)==len(set(self.ids))
        return '<article id="'+self.key+'" class="doc" hidden>'+page+'</article>'


def inventory(archive, expanded):
    folder=archive/'扩展联调' if expanded else archive
    ref='exp11' if expanded else '43'
    filename=ref+'-lab-unsigned.hap'
    report=package(folder/'build'/filename,'debug')
    root=DOCS/'static/harmony'
    if expanded:
        root/='expanded'
    counts=[]
    for name in ['routes','contracts' if expanded else 'endpoints','roles']:
        with (root/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:
            rows=list(csv.reader(f))[1:]
            if name=='routes':
                counts.append(len({r[0] for r in rows if expanded or r[2]=='路由页面'}))
            else:
                counts.append(len(rows))
    assert counts==([34,152,273] if expanded else [23,81,147])
    size=format(report['bytes'],',')
    build='扩展联调/build/' if expanded else 'build/'
    return f'''<dl>
        <div><dt>路由模板</dt><dd>{counts[0]}</dd></div>
        <div><dt>接口操作</dt><dd>{counts[1]}</dd></div>
        <div><dt>岗位检查</dt><dd>{counts[2]}</dd></div>
        </dl><details class="pkg"><summary>调试包 {ref}　{size} 字节</summary>
        <p>{escape(report['profile']['bundleName'])}<br>
        <a download href="{build}{filename}">{filename}</a></p>
        <small>SHA-256</small><code>{report['sha256']}</code></details>'''


def receipts(archive):
    from base64 import b64encode
    left=archive/'tests/thermal43'
    right=archive/'扩展联调/tests/thermal11'
    comparisons=[]
    for kind,label in [('amounts','显示价格'),('hidden','隐藏价格')]:
        pair=[]
        for width,size in [('r58','58 毫米 · 384 点'),('r80','80 毫米 · 576 点')]:
            name=width+'-'+kind+'.png'
            raw=(left/name).read_bytes()
            assert raw.startswith(b'\x89PNG') and raw==(right/name).read_bytes()
            image=b64encode(raw).decode('ascii')
            pair.append(f'''<figure><figcaption>{size}　{label}</figcaption>
              <img alt="销售单 {size}，{label}，金桂乌龙茶三盒" src="data:image/png;base64,{image}">
              <div><a href="tests/thermal43/{name}" target="_blank" rel="noopener">主版原图</a>
              <a href="扩展联调/tests/thermal11/{name}" target="_blank" rel="noopener">扩展版原图</a></div></figure>''')
        comparisons.append('<div class="printpair">'+''.join(pair)+'</div>')
    return ''.join(comparisons)


def form():
    fields=[]
    groups=[]
    for row in CHECKLIST.read_text(encoding='utf-8').splitlines():
        if row.startswith('| ') and row.endswith(' | |'):
            fields.append(row.split('|')[1].strip())
        if row.startswith('## '):
            groups.append(dict(title=row[3:],items=[]))
        if row.startswith('- [ ] '):
            groups[-1]['items'].append(row[6:])
    assert len(fields)==5 and len(groups)==6 and all(g['items'] for g in groups)
    assert sum(len(g['items']) for g in groups)==29
    return json.dumps(dict(fields=fields,sections=groups,sha256=digest(CHECKLIST)),
                      ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c')


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs=[]
        self.ids=set()

    def handle_starttag(self, tag,attrs):
        d=dict(attrs)
        if d.get('id'):
            assert d['id'] not in self.ids,d['id']
            self.ids.add(d['id'])
        if tag=='a':
            self.refs.append(d['href'])


def generate(archive, preview=False):
    page=(APP/'tools/handbook.html').read_text(encoding='utf-8')
    articles=[]
    tabs=[]
    for route,(key,label) in PAGES.items():
        file=DOCS/'public'/route.strip('/')/'index.html'
        if not preview:
            source=DOCS/'content'/(route.strip('/')+'.md')
            assert source.read_bytes()==(archive/source.relative_to(ROOT)).read_bytes(),source
            assert source.stat().st_mtime<=file.stat().st_mtime,'Run make docs'
        articles.append(Article(key).render(file))
        tabs.append(f'<a href="#{key}">{label}</a>')
    for token,value in [('LOGO',(DOCS/'static/favicon.svg').read_text(encoding='utf-8')),
                        ('RECEIPTS',receipts(archive)),('ARTICLES',''.join(articles)),('TABS',''.join(tabs)),('FIELD_TESTS',form()),
                        ('PRIMARY',inventory(archive,False)),('EXPANDED',inventory(archive,True))]:
        item='__'+token+'__'
        assert page.count(item)==1,item
        page=page.replace(item,value)
    meta=Links()
    meta.feed(page)
    meta.close()
    assert digest(CHECKLIST)==digest(archive/'真机验收单.md')
    for link in meta.refs:
        if link.startswith('#'):
            assert unquote(link[1:]) in meta.ids,link
        elif not link.startswith(('http:','https:')) and not preview:
            rel=unquote(urlsplit(link).path)
            assert not Path(rel).is_absolute() and '..' not in Path(rel).parts
            assert (archive/rel).is_file(),rel
    print('PASS',len(articles),'OINK articles,',len(meta.refs),'links, 29 blank hardware checks',
          'preview only' if preview else 'with local files verified')
    return page.encode('utf-8')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    cli=parser.add_mutually_exclusive_group()
    cli.add_argument('--preview',type=Path,help='Use a path outside the archive to review layout only')
    cli.add_argument('--check',action='store_true')
    args=parser.parse_args()
    if not __debug__:
        parser.error('Enable assertions')
    archive=args.archive.resolve()
    if args.preview and args.preview.resolve().is_relative_to(archive):
        parser.error('Use a separate preview folder')
    data=generate(archive,bool(args.preview))
    dest=args.preview or archive/FILENAME
    if args.check:
        assert dest.read_bytes()==data
        print('PASS offline reader matches rendered pages')
    else:
        dest.write_bytes(data)
