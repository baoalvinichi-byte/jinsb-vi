"""JinSB VI v2. Parse only. Never execute remote packages."""
import json, hashlib, zipfile, tempfile, re
from pathlib import Path
import tree_sitter as ts, tree_sitter_javascript as js
from pypinyin import lazy_pinyin
import sync
parser=ts.Parser(ts.Language(js.language()))
OUT=Path('vi2')
URL='https://raw.githubusercontent.com/baoalvinichi-byte/jinsb-vi/main/'
HAN=re.compile('[一-鿿]')
def sha(data):return hashlib.sha256(data).hexdigest()
def read(f):return json.loads(Path(f).read_bytes())
def write(f,obj):Path(f).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n')
def check(ok,msg):
    if not ok:raise ValueError(msg)
def dumps(obj):return json.dumps(obj,ensure_ascii=True,separators=(',',':'))
def adapt(source,maps):
    # Only rename calls reading preferences. Leave strings, comments and all
    # other calls alone. A distinct local lookup restores upstream option IDs.
    data=source.encode()
    name='__jinVi_'+sha(data)[:16]
    tree=parser.parse(data)
    check(not tree.root_node.has_error and name not in source,'Unsupported JavaScript syntax')
    todo=[tree.root_node]
    spans=[]
    while todo:
        node=todo.pop()
        if node.type=='call_expression':
            f=node.child_by_field_name('function')
            if f and f.type=='identifier' and f.text==b'pref':spans.append((f.start_byte,f.end_byte))
        todo.extend(node.named_children)
    check(spans,'No preference reader')
    for i,j in sorted(spans,reverse=True): data=data[:i]+name.encode()+data[j:]
    helper='\nfunction '+name+'(key){var v=pref(...arguments);if(typeof v!=="string")return v;switch(key){'
    for key,opts in maps.items():
        helper+='case '+dumps(key)+':switch(v){'
        for vi,original in opts.items():
            if vi!=original:helper+='case '+dumps(vi)+':return '+dumps(original)+';'
        helper+='}break;'
    data+= (helper+'}return v;}\n').encode()
    check(not parser.parse(data).root_node.has_error,'Invalid output')
    return data.decode()

def text_items(p):
    for row in p.get('prefs',[]):
        for k in ['title','label']:
            if row.get(k):yield row[k]
        for s in row.get('options',[]):
            if HAN.search(s) or re.fullmatch('[A-Za-z]+(?: [A-Za-z]+)+',s) and s not in KEEP:yield s
KEEP={'American Typewriter','Snell Roundhand','Savoye LET','DIN Condensed','Apple Pay','Face ID','Avenir Next','Cover Flow'}
def roman(s):return ' '.join(lazy_pinyin(s)).title()
def batch(strings,cache):
    need=[]
    for s in sorted(strings):
        if s in cache:continue
        if '·' in s and s.endswith(('市','州','区','县','盟','旗')) and len(s)<=18:
            cache[s]=roman(s)
        elif not re.search('[一-鿿a-zA-Z]',s):cache[s]=s
        else:need.append(s)
    if not need:return
    sp,net=sync.engine()
    lines={}
    for s in need:
        parts=re.split(r'(https?://[a-zA-Z0-9./_%#?&=+~-]+|(?<=[。！？])|\n)',s)
        lines[s]=[v.strip() for v in parts if v.strip()]
    def url(s):return s.startswith(('https://','http://'))
    pieces={x:sp.encode(x,out_type=str) for row in lines.values() for x in row if not url(x)}
    order=sorted(pieces,key=lambda x:(len(pieces[x]),x))
    output={}
    print('Cụm cần dịch:',len(order),flush=True)
    for start in range(0,len(order),32):
        words=order[start:start+32]
        inputs=[['zho_Hans' if HAN.search(x) else 'eng_Latn']+pieces[x]+['</s>'] for x in words]
        check(max(map(len,inputs))<=512,'Text too long')
        pred=net.translate_batch(inputs,target_prefix=[['vie_Latn'] for _ in words],beam_size=2,max_decoding_length=min(512,3*max(map(len,inputs))+12),no_repeat_ngram_size=4)
        for x,res in zip(words,pred,strict=True):
            val=sp.decode(res.hypotheses[0][1:]).strip()
            if not val or HAN.search(val) or not any(ch.isalnum() for ch in val):
                val=sync.translate(x) if not HAN.search(x) else roman(x)
            output[x]=val
        if start%320==0:print('Đã dịch',start+len(words),flush=True)
    for s in need:cache[s]=' '.join(x if url(x) else output[x] for x in lines[s]) or s
def localize(p,entry,cache):
    for key in ('section','name','description','author','version'):p[key]=entry[key]
    maps={}
    for row in p.get('prefs',[]):
        for k in ('title','label'):
            if row.get(k):row[k]=cache[row[k]]
        if row.get('label') and not row.get('title'):row['title']=row['label']
        if not row.get('options'):continue
        opts=row['options']
        check(len(set(opts))==len(opts),'Duplicate option')
        pairs={}
        for i,old in enumerate(opts):
            vi=cache.get(old,old)
            if vi in pairs or (vi in opts and vi!=old):vi+=' ('+str(i+1)+')'
            while vi in pairs or (vi in opts and vi!=old):vi+='+'
            pairs[vi]=old
        new=list(pairs)
        if opts!=new:
            check(row['key'] not in maps,'Duplicate key')
            maps[row['key']]=pairs
            if row.get('default') in opts:row['default']=new[opts.index(row['default'])]
            row['options']=new
            check([pairs[v] for v in row['options']]==opts,'Option mismatch')
    if maps:p['script']=adapt(p['script'],maps)
    return (json.dumps(p,ensure_ascii=False,separators=(',',':'))+'\n').encode()
def build(z):
    base=z.namelist()[0]
    source=json.loads(z.read(base+'repo.json'))
    old=read('repo.json')
    prev={p['id']:p for p in old['packages']}
    for code,value in read('terms-vi.json').items():
        if code.startswith('@'):sync.REVIEWED[tuple(code[1:].split('|'))]=value
    # Share translations across runs. Retry new catalog text by sentence
    # when the first translation contains untranslated names.
    cache=read('vi-memory.json') if Path('vi-memory.json').exists() else {}
    orig=sync.translate
    def translate_catalog(text):
        if text in cache:return cache[text]
        try: return orig(text)
        except ValueError:
            batch({text},cache)
            return cache[text]
    sync.translate=translate_catalog
    try:
        comparison=dict(old,packages=[dict(x,version=re.sub(r'-vi2(?:\.\d+)?$','',x['version'])) if x['file'].startswith(URL+'vi2/') else x for x in old['packages']])
        doc,state=sync.merge(comparison,source,read('source-state.json'))
    finally:
        sync.translate=orig
    cache.update({k:v for k,v in read('terms-vi.json').items() if not k.startswith('@')})
    OUT.mkdir(exist_ok=True)
    pending=[]
    issues={}
    labels=set()
    for raw,q in zip(source['packages'],doc['packages'],strict=True):
        key=q['id']
        path=base+raw['file'].split('?')[0]
        if path not in z.NameToInfo or z.getinfo(path).file_size>2097152:issues[key]='Missing or too large'
        elif sha(data:=z.read(path))!=raw['sha256'].lower():issues[key]='SHA-256 mismatch'
        if key in issues:
            if prev.get(key,{}).get('file','').startswith(URL+'vi2/'):
                q.update(prev[key])
                state[key]=read('source-state.json')[key]
            continue
        p=json.loads(data)
        check(p['id']==key and p['version']==q['version'],key)
        q['version']+='-vi2'
        last=prev.get(key,{}).get('version','')
        if last.startswith(q['version']+'.') and last[len(q['version'])+1:].isdigit():
            q['version']=last
        pending.append((p,q))
        labels.update(text_items(p))
    check(len(pending)>=len(doc['packages'])*0.90,'Too many invalid packages')
    batch(labels,cache)
    for p,q in pending:
        data=localize(p,q,cache)
        old_row=prev.get(q['id'],{})
        if old_row.get('version')==q['version'] and sha(data)!=old_row.get('sha256'):
            label,_,revision=q['version'].partition('-vi2')
            q['version']=label+'-vi2.'+str(int(revision.lstrip('.') or '0')+1)
            p['version']=q['version']
            data=(json.dumps(p,ensure_ascii=False,separators=(',',':'))+'\n').encode()
        check(len(data)<=2097152,q['id'])
        h=sha(data)
        dest=OUT/(h+'.json')
        if not dest.exists():dest.write_bytes(data)
        saved=dest.read_bytes()
        check(sha(saved)==h,'Output checksum')
        parsed=json.loads(saved)
        check(parsed['id']==q['id'] and parsed['version']==q['version'],'Wrong package')
        q.update(file=URL+dest.as_posix(),sha256=h)
    print('V2:',len(pending),'Chờ nguồn sửa:',len(issues),'Cài đặt:',sum(len(p.get('prefs',[]))for p,q in pending))
    write('vi-memory.json',dict(sorted(cache.items())))
    write('vi-pending.json',issues)
    if old!=doc:write('repo.json',doc)
    if read('source-state.json')!=state:write('source-state.json',state)
if __name__=='__main__':
    with tempfile.TemporaryDirectory() as d:
        archive=Path(d)/'source.zip'
        sync.get('https://codeload.github.com/007over/jinsb-zh/zip/refs/heads/main',archive)
        with zipfile.ZipFile(archive) as z:build(z)
