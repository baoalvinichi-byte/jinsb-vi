"""Translate one verified snapshot, then publish only complete results."""
import copy, json, os, sys, zipfile
from pathlib import Path
import sync, v2
from v2 import read, write, check


def prepare():
    sync.get('https://codeload.github.com/007over/jinsb-zh/zip/refs/heads/main','source.zip')
    needed=set()
    class Collected(Exception): pass
    def collect(text):
        needed.add(text)
        return text
    def finish(labels,cache):
        needed.update(labels)
        for text in needed:
            if text in sync.TERMS:cache.setdefault(text,sync.TERMS[text])
        todo=sorted(needed-cache.keys())
        write('seed.json',cache)
        write('words.json',todo)
        count=min(16,max(1,(len(todo)+419)//420))
        print('Cần dịch',len(todo),'Chia thành',count)
        with open(os.environ['GITHUB_OUTPUT'],'a') as out:
            print('matrix='+json.dumps(list(range(count))),file=out)
        raise Collected
    sync.translate=collect
    v2.batch=finish
    with zipfile.ZipFile('source.zip') as z:
        try:v2.build(z)
        except Collected:return
    raise RuntimeError('Missing translation plan')


def translate(i,count):
    words=read('words.json')[i::count]
    cache={}
    v2.batch(words,cache)
    check(set(cache)==set(words),'Incomplete batch')
    write(f'part-{i}.json',cache)


def icon(p):
    if str(p.get('icon')).startswith('icons/'):
        p['icon']=sync.BASE+p['icon']


def publish():
    cache=read('seed.json')
    for f in sorted(Path('.').glob('part-*.json')):cache.update(read(f))
    check(all(s in cache and (cache[s].strip() or not s.strip()) for s in read('words.json')),'Missing translations')
    write('vi-memory.json',cache)
    localize=v2.localize
    def safe(p,q,mem):
        icon(p)
        draft=copy.deepcopy(p)
        try:
            data=localize(draft,q,mem)
            p.update(draft)
            return data
        except ValueError as err:
            if str(err)!='No preference reader':raise
            print('Giữ giá trị lựa chọn:',q['id'])
            rows=[(r,r.pop('options')) for r in p.get('prefs',[]) if 'options' in r]
            localize(p,q,mem)
            for r,opts in rows:
                r['options']=opts
                hints=[str(j+1)+'. '+mem.get(x,x) for j,x in enumerate(opts)]
                if any(mem.get(x,x)!=x for x in opts) and len(opts)<=8 and r.get('title'):
                    r['title']+=' ('+' / '.join(hints)+')'
            return (json.dumps(p,ensure_ascii=False,separators=(',',':'))+'\n').encode()
    v2.localize=safe
    custom='com.baoalvinichi.pulloverpro'
    old=next(r for r in read('repo.json')['packages'] if r['id']==custom)
    with zipfile.ZipFile('source.zip') as z:
        src=json.loads(z.read(z.namelist()[0]+'repo.json'))['packages']
        v2.build(z)
    doc=read('repo.json')
    rows=doc['packages']
    check(len(rows)==len(src)+1 and {r['id'] for r in rows}=={r['id'] for r in src}|{custom},'Unexpected catalog')
    updated=next(r for r in rows if r['id']==custom)
    upgrade=(old.get('version')=='1.5.0' and old.get('sha256')=='a86263b6a2ade26d6dcc59d6e95e6f3f65407027b4e3a1c3517a83efb6fd4d4a'
             and updated.get('version')=='1.6.0' and updated.get('sha256')=='a376e62cb5c23414d17332542d2dd926d52ecb53904f87c32ca3dedf9f623ec7')
    check(updated==old or upgrade,'Custom package changed')
    for row in rows:
        if row['id']!=custom:icon(row)
        if row['file'].startswith(v2.URL+'vi2/'):
            data=(v2.OUT/(row['sha256']+'.json')).read_bytes()
            p=json.loads(data)
            check(v2.sha(data)==row['sha256'] and (p['id'],p['version'])==(row['id'],row['version']),row['id'])
    write('repo.json',doc)
    print('Đã kiểm tra',len(rows),'gói')


if __name__=='__main__':
    {'prepare':prepare,'translate':translate,'publish':publish}[sys.argv[1]](*map(int,sys.argv[2:]))
