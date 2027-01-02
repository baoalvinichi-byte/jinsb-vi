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
    # Verified author downloads. Keep the authors' package bytes and version.
    pins={
        "com.adnan120hz.alwaysshowdynamicisland": {
            "url": "https://raw.githubusercontent.com/adnan120hz/jinsb-cc-fix/614e6b4651ce7b526c364319cb8fd4d1f2a9e210/public/packages/com.adnan120hz.alwaysshowdynamicisland-1.0.0.json",
            "sha256": "e2a6b68a385152731d57aa993e30e201f7b8d3d242bca8d31fa82648233844e7",
            "version": "1.0.0",
            "source": "1.0.0-zh1"
        },
        "com.adnan120hz.dynamicislandcustomphoto": {
            "url": "https://raw.githubusercontent.com/adnan120hz/jinsb-cc-fix/6b0e671520d21b2362bcd2fd70692b7ca0341e3c/public/packages/com.adnan120hz.dynamicislandcustomphoto-1.1.1.json",
            "sha256": "fb09632909121e11451dc4c602f31f0a93672484cbc65baead85e9079f70b7b3",
            "version": "1.1.1",
            "source": "1.1.1-zh1"
        },
        "com.adnan120hz.dynamicislanddemonslayer": {
            "url": "https://raw.githubusercontent.com/adnan120hz/jinsb-cc-fix/614e6b4651ce7b526c364319cb8fd4d1f2a9e210/public/packages/com.adnan120hz.dynamicislanddemonslayer-1.0.0.json",
            "sha256": "257089302da999ae50998286078794953475f4c0d86e19d64ac9a0e80cd82d97",
            "version": "1.0.0",
            "source": "1.0.0-zh1"
        },
        "com.adnan120hz.dynamicislanddetectiveconan": {
            "url": "https://raw.githubusercontent.com/adnan120hz/jinsb-cc-fix/614e6b4651ce7b526c364319cb8fd4d1f2a9e210/public/packages/com.adnan120hz.dynamicislanddetectiveconan-1.0.0.json",
            "sha256": "2edca97c73cd10592aa39918d97f0cfc74ea62d4b9730ee4b9fad1c37a9729aa",
            "version": "1.0.0",
            "source": "1.0.0-zh1"
        },
        "com.adnan120hz.dynamicislanddoraemon": {
            "url": "https://raw.githubusercontent.com/adnan120hz/jinsb-cc-fix/614e6b4651ce7b526c364319cb8fd4d1f2a9e210/public/packages/com.adnan120hz.dynamicislanddoraemon-1.0.0.json",
            "sha256": "af905c58ef966bd7cb8a7be5d1325ae463c8f4941f6699a88308dadba620fce2",
            "version": "1.0.0",
            "source": "1.0.0-zh1"
        },
        "com.adnan120hz.dynamicislanddragonball": {
            "url": "https://raw.githubusercontent.com/adnan120hz/jinsb-cc-fix/614e6b4651ce7b526c364319cb8fd4d1f2a9e210/public/packages/com.adnan120hz.dynamicislanddragonball-1.0.0.json",
            "sha256": "10a93c5f80ed39a36801f0bbfe60a371e30f48feb4d0187876b9e7fa31839693",
            "version": "1.0.0",
            "source": "1.0.0-zh1"
        },
        "com.adnan120hz.dynamicislandjujutsukaisen": {
            "url": "https://raw.githubusercontent.com/adnan120hz/jinsb-cc-fix/614e6b4651ce7b526c364319cb8fd4d1f2a9e210/public/packages/com.adnan120hz.dynamicislandjujutsukaisen-1.0.0.json",
            "sha256": "d6bb5303553cdeee567d7de5e8eb5ebb180a8fd2f433e316337da04321510c92",
            "version": "1.0.0",
            "source": "1.0.0-zh1"
        },
        "com.adnan120hz.dynamicislandnaruto": {
            "url": "https://raw.githubusercontent.com/adnan120hz/jinsb-cc-fix/614e6b4651ce7b526c364319cb8fd4d1f2a9e210/public/packages/com.adnan120hz.dynamicislandnaruto-1.0.1.json",
            "sha256": "ad65a2ffdc040f23f1a4df7f38fc99428f26c527ac6f67a90b54c5e3f88d058c",
            "version": "1.0.1",
            "source": "1.0.1-zh1"
        },
        "com.adnan120hz.dynamicislandonepiece": {
            "url": "https://raw.githubusercontent.com/adnan120hz/jinsb-cc-fix/614e6b4651ce7b526c364319cb8fd4d1f2a9e210/public/packages/com.adnan120hz.dynamicislandonepiece-1.0.0.json",
            "sha256": "6a711cf4cd792d356f22556ec8854eb9a212c566332c9a679d262527ada0090d",
            "version": "1.0.0",
            "source": "1.0.0-zh1"
        },
        "com.adnan120hz.dynamicislandpokemon": {
            "url": "https://raw.githubusercontent.com/adnan120hz/jinsb-cc-fix/614e6b4651ce7b526c364319cb8fd4d1f2a9e210/public/packages/com.adnan120hz.dynamicislandpokemon-1.0.0.json",
            "sha256": "533c03d918b54d7aecc888ccc4383b5029941c707ec6879174ceee02b1bdcd70",
            "version": "1.0.0",
            "source": "1.0.0-zh1"
        },
        "com.adnan120hz.dynamicislandshinchan": {
            "url": "https://raw.githubusercontent.com/adnan120hz/jinsb-cc-fix/614e6b4651ce7b526c364319cb8fd4d1f2a9e210/public/packages/com.adnan120hz.dynamicislandshinchan-1.0.0.json",
            "sha256": "6927d9590a1e4b55ea0bfe8fb6d5b6f30d7764b06f7552ee089ba8e656063ffe",
            "version": "1.0.0",
            "source": "1.0.0-zh1"
        },
        "com.adnan120hz.dynamicislandupinipin": {
            "url": "https://raw.githubusercontent.com/adnan120hz/jinsb-cc-fix/614e6b4651ce7b526c364319cb8fd4d1f2a9e210/public/packages/com.adnan120hz.dynamicislandupinipin-1.0.0.json",
            "sha256": "2469172ac38ff2a7fb18ccef7c3902e7c0b6c33309c7d7040314f6ed69436ad9",
            "version": "1.0.0",
            "source": "1.0.0-zh1"
        },
        "dev.0ruka.paddock": {
            "url": "https://raw.githubusercontent.com/jamie950315/jinsb-tweaks/38f2a083e9efe2844df697cc9b2edb567f4826fd/packages/dev.0ruka.paddock-0.1.7.json",
            "sha256": "0caf5c79c95e0cbcd9d48dc63e8e7f34e7dbe9dacf6c749095ba15c8d8fc13e0",
            "version": "0.1.7",
            "source": "0.1.7-zh1"
        },
        "my.source.wechatantigroup": {
            "url": "https://raw.githubusercontent.com/QQ127/jinsb-my-source/1387ecb6e2818114b43fe89f8895b6f42d97f7cd/packages/my.source.wechatantigroup-1.0.3.json",
            "sha256": "8846f95042eecc062efda662e537cf562a3e4269fd02044c14b093712b4dcceb",
            "version": "1.0.3",
            "source": "1.0.3"
        }
    }
    manifest={r['id']:r for r in json.loads(z.read(base+'sources.json')) if r['id'] in pins}
    restored=0
    pending=[]
    issues={}
    labels=set()
    for raw,q in zip(source['packages'],doc['packages'],strict=True):
        key=q['id']
        path=base+raw['file'].split('?')[0]
        if path not in z.NameToInfo or z.getinfo(path).file_size>2097152:issues[key]='Missing or too large'
        elif sha(data:=z.read(path))!=raw['sha256'].lower():issues[key]='SHA-256 mismatch'
        if key in issues and key in pins:
            pin=pins[key]
            ref=manifest.get(key,{})
            if (q['version']==pin['source'] and ref.get('upstream_sha256')==pin['sha256']
                    and ref.get('upstream_version')==pin['version']):
                q.update(file=pin['url'],sha256=pin['sha256'],version=pin['version'])
                del issues[key]
                restored+=1
                continue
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
    print('Gói gốc đã đối chiếu:',restored)
    check(len(pending)+restored>=len(doc['packages'])*0.90,'Too many invalid packages')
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
    add_bao(doc,state)
    if old!=doc:write('repo.json',doc)
    if read('source-state.json')!=state:write('source-state.json',state)

# PullOver Pro Bảo Alvinichi • GPL-3.0. UI fork of the pinned Vietnamese release.
def add_bao(doc,state):
    key='com.baoalvinichi.pulloverpro'
    upstream='2331312716cfc153c3ebde4151489fad27338831d91b806db26c56d84411315d'
    data=(OUT/(upstream+'.json')).read_bytes()
    check(sha(data)==upstream,'PullOver base mismatch')
    p=json.loads(data)
    check(p['id']=='com.johndie.pulloverpro' and key not in state,'Duplicate package')
    p.update(id=key,name='PullOver Pro Bảo Alvinichi',version='1.6.0',author='Bảo Alvinichi · c1d3r · Jond_ie',description='Hiệu ứng mở và thu Dock riêng, kính tối đến 100%, biểu tượng từ 10%. Tìm nhanh ứng dụng không dấu. Tuỳ chỉnh chạm đơn và chạm kép cho tay nắm và biểu tượng. Tay nắm thu gọn từ 10 × 20 điểm. Lọc tiện ích hệ thống và trượt trang theo ngón tay. Chạm tay nắm để xem ứng dụng đã ghim. Chạm biểu tượng một lần để mở cửa sổ, hai lần để mở toàn màn hình. Chạm + để chọn ứng dụng, vuốt ngang để chuyển trang. Tắt bản gốc trước khi dùng. Cần giữ JinSB chạy nền. Dựa trên PullOver Pro 1.1.2, GPL-3.0, sửa ngày 02/01/2027.')
    opts=[]
    def opt(k,t,d,*a):
        q=dict(key=k,title=t,default=d)
        if not a:q.update(kind='switch')
        elif len(a)==1:q.update(kind='choice',options=a[0])
        else:q.update(kind='slider',min=a[0],max=a[1],step=a[2])
        opts.append(q)
    opts.append(dict(kind='note',title='Chỉ bật một bản PullOver. Chạm +, vuốt trái hoặc phải để đổi trang, chọn biểu tượng rồi nhấn Xong. Tắt Cửa sổ nổi để mở toàn màn hình. Vuốt tắt JinSB sẽ dừng tiện ích.'))
    opt('floatBA','Cửa sổ nổi trên ứng dụng khác',True)
    opt('widthBA','Chiều rộng cửa sổ (%)',80,60,90,5)
    opt('showSystemBA','Hiện thêm ứng dụng hệ thống',False)
    opts.append(dict(kind='note',title='Bật Hiện thêm ứng dụng hệ thống nếu ứng dụng Apple cần ghim bị ẩn. Vuốt ngang để chuyển trang, kéo nhẹ rồi thả để quay lại.'))
    opt('miniW','Chiều rộng khi thu gọn (điểm)',44,10,48,2)
    opt('miniH','Chiều cao khi thu gọn (điểm)',54,20,72,2)
    opt('idleIcon','Biểu tượng tay nắm khi nghỉ','Lưới nhiều màu',['Lưới nhiều màu','Ứng dụng ghim đầu tiên','Ứng dụng vừa mở'])
    opt('glassTint','Độ tối của kính Dock (%)',18,0,100,1)
    opts.append(dict(kind='note',title='Giữ biểu tượng trên thanh dọc rồi kéo lên hoặc xuống để đổi thứ tự. Thả ở nút chuyển trang để chuyển sang trang bên cạnh. Khi đóng danh sách, thời gian chờ thu gọn được tính lại.'))
    opt('dockSize','Cỡ gốc biểu tượng (điểm)',60,44,76,2)
    opt('scaleRail','Cỡ biểu tượng thanh dọc (%)',100,10,100,1)
    for k,t in [('railIn','Hiệu ứng mở Dock'),('railOut','Hiệu ứng thu Dock')]:
        opt(k,t,'Trượt và thu phóng',['Trượt và thu phóng','Trượt','Thu phóng','Mờ dần','Không hiệu ứng'])
    opt('railTime','Thời gian hiệu ứng (ms)',180,80,450,10)
    opt('glass','Liquid Glass cho toàn bộ bảng nổi',True)
    opt('tintBA','Màu tay nắm','Tự động',['Tự động','Xanh dương','Đỏ','Tím','Xanh lá'])
    opt('alphaBA','Độ đậm tay nắm (%)',90,25,100,5)
    actions=['Yêu thích','Chọn ứng dụng','Gần đây','Mở ứng dụng đã ghim','Thu gọn']
    taps=['Cửa sổ nổi','Toàn màn hình','Chọn ứng dụng','Gần đây','Đóng danh sách','Không làm gì']
    opt('iconOneBA','Biểu tượng · Chạm một lần',taps[0],taps)
    opt('iconTwoBA','Biểu tượng · Chạm hai lần',taps[1],taps)
    opt('gripOneBA','Tay nắm · Chạm một lần',actions[0],actions+['Tìm ứng dụng'])
    opt('gripTwoBA','Tay nắm · Chạm hai lần','Tắt',['Tắt']+actions+['Tìm ứng dụng'])
    opts.append(dict(kind='note',title='Trong +, chạm Tìm ứng dụng rồi gõ không dấu. Chạm kết quả để ghim hoặc bỏ ghim. Tắt chạm hai lần trên tay nắm để chạm một lần phản hồi ngay. Bật Cửa sổ nổi để dùng chế độ này.'))
    opt('holdBA','Nhấn giữ','Kéo để chọn',['Kéo để chọn']+actions+['Không làm gì'])
    opt('swipeBA','Vuốt ngang','Mở ứng dụng đã ghim',actions+['Không làm gì'])
    titles={'recentApps':'Số ứng dụng gần đây','quickSwitchScale':'Độ phóng đại khi kéo chọn','hideLabels':'Ẩn tên ứng dụng','leftHanded':'Đặt tay nắm bên trái','darkHandle':'Tay nắm tối màu','closeOnHome':'Đóng cửa sổ khi về màn hình chính','hideInLandscape':'Ẩn khi xoay ngang','haptics':'Rung phản hồi','aboveKeyboard':'Đưa tay nắm lên trên bàn phím','autoNub':'Tự thu gọn tay nắm','autoNubTime':'Chờ trước khi thu gọn (giây)'}
    for q in p['prefs']:
        if q.get('key') in titles:opts.append(dict(q,title=titles[q['key']]))
    opts.append(dict(kind='note',title='Kéo dọc để đổi vị trí. Khi nhấn giữ ở chế độ kéo chọn, kéo biểu tượng ra giữa màn hình để mở toàn màn hình.'))
    p['prefs']=opts
    s=p['script']
    def sub(a,b):
        nonlocal s
        check(s.count(a)==1,'UI base mismatch: '+a[:38])
        s=s.replace(a,b)
    sub('com.johndie.pullover.jinsb',key+'.settings')
    sub('const VERSION = "1.1.2-zh1";', 'const VERSION = "1.6.0-BA";')
    sub(r'把快速切换的应用\n拖到这里打开','Kéo biểu tượng vào đây\\nđể mở toàn màn hình')
    sub('打开 ','Mở ')
    sub('这个应用没能启动。请先打开它一次，再拉出来悬浮。','Không thể khởi chạy. Hãy mở ứng dụng một lần rồi thử lại.')
    sub('这个应用已经在屏幕上打开了，现在无法拉出来悬浮。','Ứng dụng đang mở trên màn hình này.')
    sub('const MARGIN = 50;', 'let MARGIN = 50;')
    sub('function layout() {', '''function layout() {
  MARGIN=Math.max(50,Math.round(W*(1-(Number(pref('widthBA'))||80)/100)));
  ui.handle.call('setAlpha:',(Number(pref('alphaBA'))||90)/100);
  const tint={'Xanh dương':'systemBlueColor','Đỏ':'systemRedColor','Tím':'systemPurpleColor','Xanh lá':'systemGreenColor'}[pref('tintBA')];
  ui.blur.contentView().setBackgroundColor_(tint?color(tint).call('colorWithAlphaComponent:',0.48):color('clearColor'));
''')
    sub('l ? travel() - 30 : 0','l ? travel() - 30 : MARGIN-50')
    sub('left() ? travel() - 30 : 0','left() ? travel() - 30 : MARGIN-50')
    sub('left() ? -30 : W - MARGIN','left() ? -30 : W - 50')
    sub('function quickSwitchApps() {','function quickSwitchApps(recentOnly) {')
    style=next(line for line in s.splitlines() if '收藏应用' in line)
    sub(style,'  if (!recentOnly) return selectedBA();')
    sub('String(__jinVi_de4226745586a7e4("favorites") || "")','String("com.apple.MobileSMS,com.apple.mobilesafari")')

    sub('  const app = menu.apps[menu.row], carried = !!menu.icon, over = menu.over;', '''  const app = menu.apps[menu.row], carried = !!menu.icon, over = menu.over;
  endMenu();startIdle();if(carried&&!over)return;
  chooseBA(app,carried);
}
function chooseBA(app,full){
  if(!app)return;
  const carried=full||!pref('floatBA')||app===frontApp,over=true;
  if(carried)pin(app);''')
    sub('if (open) close(); else show();','tapBA();')
    sub('else if (name === "backdrop") close();','else if (name === "backdrop") hitBA(recognizer);')
    sub('if (step === 1) showMenu();', '''if (step === 1) {
    if(pref('holdBA')==='Không làm gì')return;
    dismissBA(); if(open)return;
    if(pref('holdBA')==='Kéo để chọn')showMenu();else actionBA(pref('holdBA'));
  }''')
    sub('const sideways = open ||', "if(pref('swipeBA')==='Không làm gì'&&Math.abs(speed[0])>Math.abs(speed[1]))return true; dismissBA(); const sideways = open ||")
    sub('  if (!drag.sideways) {', '''  if(drag.sideways&&!open&&(!pref('floatBA')||pref('swipeBA')!=='Mở ứng dụng đã ghim')){
    if(ended||cancelled){drag=null;if(ended&&moved[0]*(left()?1:-1)>24)actionBA(pref('swipeBA'));else startIdle();}return true;
  }
  if (!drag.sideways) {''')
    sub('function closeNow() {','function closeNow() { dismissBA();clearRailBA();catalogBA=null;')
    sub('if (hide && (open || menu)) close();','if(hide)dismissBA(); if (hide && (open || menu)) close();')
    sub('function close() {','function close() { dismissBA();')
    sub('function show() {','function show() { dismissBA();')
    sub('ui.handle.setAccessibilityLabel_("PullOver");','ui.handle.setAccessibilityLabel_("PullOver Pro Bảo Alvinichi");')
    # Common glass surfaces and a page gesture limited to the open panel.
    blur=next(line for line in s.splitlines() if 'ui.blur.setEffect_' in line)
    sub(blur,"  ui.blur.setEffect_(glassBA(!!pref('darkHandle')));")
    sub('else if (name === "pan") panned(recognizer);','else if (name === "pan") {if(board)swipePageBA(recognizer);else panned(recognizer);}')
    sub('view.setBackgroundColor_(color("secondarySystemBackgroundColor"));', '''view.setClipsToBounds_(true); view.layer().call('setCornerRadius:',16);
  surfaceBA(view,HANDLE[0],height,false);''')
    sub('row.setBackgroundColor_(color("secondarySystemBackgroundColor"));', '''row.setBackgroundColor_(color('clearColor'));''')
    sub('!open && !menu) setNubbed(true, true)', '!open && !menu && !board && !drag) setNubbed(true, true)')
    sub('nubbed = !!Number(state.call("objectForKey:", "nubbed") || 0);','nubbed = false;')
    sub('const l = left(), x = (l ? travel() - 30 : MARGIN-50) + (nubbed ? (l ? -40 : 40) : 0);','const l=left(), span=handleWidthBA(), x=l?travel()+span-HANDLE[0]:MARGIN-span;')
    sub('[x, shownY, HANDLE[0], HANDLE[1]]','[x, shownY, HANDLE[0], handleHeightBA()]')
    sub('(H + height) / 2 - HANDLE[1]', '(H + height) / 2 - handleHeightBA()')
    sub('keyTop - HANDLE[1] - ABOVE','keyTop - handleHeightBA() - ABOVE')
    sub('ui.handle.addSubview_(ui.icon);','ui.handle.addSubview_(ui.icon); makeBadgeBA();')
    sub('ui.icon.setImage_(iconOf(app));','ui.icon.setImage_(iconOf(app)); updateBadgeBA();')
    sub('open = true;\n  animate(0.3, 2, () => move(1));','open = true; updateBadgeBA();\n  animate(0.3, 2, () => move(1));')
    sub('open = false;\n  const id = ++openId;', 'open = false; updateBadgeBA();\n  const id = ++openId;')
    sub('else if (name === "hold") held(recognizer);','else if (name === "hold") { if(board && board.mode==="fav") sortBA(recognizer); else held(recognizer); }')
    sub('ui.handle.setBackgroundColor_(color("whiteColor").call("colorWithAlphaComponent:", 0.1));','ui.handle.setBackgroundColor_(color("clearColor"));')
    s=s[:s.index('function shapeHandle()')]+'''function shapeHandle(){
  placeHandle(handleY);
  const h=handleHeightBA(),w=handleWidthBA(),side=Math.min(30,w-6,h-8),cx=left()?HANDLE[0]-w/2:w/2;
  ui.blur.call('setFrame:',[0,0,HANDLE[0],h]);
  ui.blur.layer().call('setCornerRadius:',Math.min(h/2,w/2));
  ui.handle.layer().call('setCornerRadius:',Math.min(h/2,w/2));
  ui.icon.call('setFrame:',[cx-side/2,(h-side)/2,side,side]);
  ui.badge.call('setCenter:',[cx,h/2]);
  const scale=side/30;ui.badge.call('setTransform:',[scale,0,0,scale,0,0]);updateBadgeBA();
}
'''+s[s.index('function shadow(view)'):]
    s=s.split('function __jinVi_de4226745586a7e4(key)')[0].replace('__jinVi_de4226745586a7e4(', 'pref(')
    s+=r'''
// Giao diện Bảo Alvinichi • 02-01-2027. GPL-3.0, giữ nguyên tác giả gốc.
let board=null, pendingTap=0, lastTap=0, catalogBA=null;
const baKey='bao.favorite.ids';
function selectedBA(){
  const text=state.call('stringForKey:',baKey);
  if(text){ try { const a=JSON.parse(String(text)); if(Array.isArray(a))return a; } catch(e){} }
  return ["com.apple.MobileSMS","com.apple.mobilesafari"];
}
function choicesBA(){
  if(catalogBA)return catalogBA;
  const all=shared('SBApplicationController'), get=k=>all.call('valueForKeyPath:', 'allInstalledApplications.'+k);
  const ids=get('bundleIdentifier'), names=get('displayName');
  if(!Array.isArray(ids)||!Array.isArray(names)||ids.length!==names.length)return [];
  catalogBA=ids.map((id,i)=>({id,title:names[i]})).filter(a=>typeof a.id==='string' && typeof a.title==='string' && a.title.trim() && a.id!=='com.apple.springboard').sort((a,b)=>a.title.localeCompare(b.title));
  return catalogBA;
}
function handleWidthBA(){return nubbed?clamp(Number(pref('miniW'))||44,10,48):50;}
function handleHeightBA(){return nubbed?clamp(Number(pref('miniH'))||54,20,72):54;}
function makeBadgeBA(){
  const badge=ui.badge=make('UIView').call('initWithFrame:',[0,0,30,30]);
  badge.setUserInteractionEnabled_(false);badge.setBackgroundColor_(color('blackColor'));badge.layer().call('setCornerRadius:',7);
  ['Green','Yellow','Orange','Red','Indigo','Red','Pink','Teal','Blue'].forEach((c,i)=>{
    const cell=make('UIView').call('initWithFrame:',[4.5+i%3*7.5,4.5+Math.floor(i/3)*7.5,5.5,5.5]);
    cell.setBackgroundColor_(color('system'+c+'Color'));cell.layer().call('setCornerRadius:',1.55);badge.addSubview_(cell);
  });ui.handle.addSubview_(badge);
}
function updateBadgeBA(){
  if(!ui||!ui.badge)return;
  const choice=pref('idleIcon');
  const id=open||choice==='Ứng dụng vừa mở'?pinned:choice==='Ứng dụng ghim đầu tiên'?selectedBA()[0]:null;
  const image=id?iconBA(id):null;
  ui.badge.setHidden_(!!image);ui.icon.setHidden_(!image);if(image)ui.icon.setImage_(image);
}
function moveIDBA(list,id,target){
  const a=list.indexOf(id),z=list.indexOf(target);if(a<0||z<0||a===z)return list;
  const next=list.slice();next.splice(a,1);next.splice(z,0,id);return next;
}
function sortBA(r){
  const b=board;if(!b||!b.ids)return;
  const phase=r.state(),p=r.call('locationInView:',ui.backdrop),x=p[0]-b.x,y=p[1]-b.y;
  const i=Math.floor((y-b.top)/b.row);
  if(phase===1){
    b.dirty=true;
    if(x<0||x>=b.w||i<0||i>=b.ids.length)return;
    ++pendingTap;b.waiting=null;lastTap=0;b.sort={start:i,to:i,y};
    b.view.call('bringSubviewToFront:',b.cells[i]);tick();
  }
  const s=b.sort;if(!s)return;
  const to=clamp(i,0,b.ids.length-1);
  if(phase===1||phase===2){
    const dy=clamp(y-s.y,-s.start*b.row,(b.ids.length-1-s.start)*b.row);
    b.cells[s.start].call('setTransform:',[1.08,0,0,1.08,0,dy]);
    if(to!==s.to){s.to=to;tick();animate(0.15,0,()=>b.cells.forEach((v,j)=>{
      if(j===s.start)return;
      const step=j>s.start&&j<=to?-1:j<s.start&&j>=to?1:0;
      v.call('setTransform:',[1,0,0,1,0,step*b.row]);
    }));}return;
  }
  b.sort=null;let page=b.page;
  if(phase===3&&x>=-40&&x<=b.w+40&&y>=0&&y<=b.h){
    let dest=b.ids[to];
    if(y<b.top&&page>0){dest=b.fav[page*b.per-1];page--;}
    else if(y>=b.top+b.row*b.ids.length&&y<b.h-46&&page+1<b.pages){page++;dest=b.fav[page*b.per];}
    const list=selectedBA(),next=moveIDBA(list,b.ids[s.start],dest);
    if(next!==list){state.call('setObject:forKey:',JSON.stringify(next),baKey);favorites=null;tick();}
  }
  after(0.01,()=>{if(board===b)panelBA('fav',page);});
}
let savedRailBA=null;
function clearRailBA(){
  if(savedRailBA){savedRailBA.view.removeFromSuperview();savedRailBA=null;}
}
function railMotionBA(b,opening,done){
  const mode=pref(opening?'railIn':'railOut')||'Trượt và thu phóng';
  const duration=clamp(Number(pref('railTime'))||180,80,450)/1000;
  const slide=mode.startsWith('Trượt'),zoom=mode.includes('phóng');
  const scale=zoom?0.68:1,dx=slide?(left()?-1:1)*(b.w+8):0;
  const set=visible=>{
    b.view.call('setTransform:',visible?[1,0,0,1,0,0]:[scale,0,0,scale,dx,0]);
    b.view.call('setAlpha:',visible?1:0);
  };
  if(mode==='Không hiệu ứng'){set(opening);if(done)done();return;}
  if(opening)set(false);
  animate(duration,opening?2:1,()=>set(opening));
  if(done)after(duration,done);
}
function closeRailBA(){
  const b=board;if(!b||b.mode!=='fav')return dismissBA();
  if(b.closing)return;
  const token={};b.closing=token;++pendingTap;
  railMotionBA(b,false,()=>{if(board===b&&b.closing===token)dismissBA();});
}
function presentRailBA(b){
  b.closing=false;
  board=b;b.waiting=null;++idleId;
  b.hold=gesture('UILongPressGestureRecognizer','hold',ui.backdrop);
  b.hold.call('setMinimumPressDuration:',0.38);
  b.pan=gesture('UIPanGestureRecognizer','pan',ui.backdrop);
  b.view.setHidden_(false);

  ui.handle.setHidden_(true);ui.backdrop.call('setAlpha:',1);
  railMotionBA(b,true);
}
function dismissBA(){
  ++pendingTap; lastTap=0;gripTimeBA=0;
  if(!board)return;
  if(board.hold)ui.backdrop.call('removeGestureRecognizer:',board.hold);
  if(board.pan)ui.backdrop.call('removeGestureRecognizer:',board.pan);
  clearRailBA();
  if(board.mode==='fav'&&board.page===0&&!board.sort&&!board.dirty){
    board.view.setHidden_(true);board.hold=null;board.pan=null;savedRailBA=board;
  }else board.view.removeFromSuperview();
  board=null;setNubbed(false,true);updateBadgeBA();ui.handle.setHidden_(false);
  ui.backdrop.setBackgroundColor_(color('blackColor').call('colorWithAlphaComponent:',0.5));
  if(!open)ui.backdrop.call('setAlpha:',0);
  startIdle();
}
function glassBA(dark){
  if(pref('glass')){
    try{const g=cls('UIGlassEffect');if(g&&has(g,'effectWithStyle:')){
      const fx=g.call('effectWithStyle:',1);if(fx)return fx;
    }}catch(e){}
  }
  return cls('UIBlurEffect').call('effectWithStyle:',pref('glass')?(dark?17:16):(dark?2:4));
}
function surfaceBA(view,w,h,dark,rail){
  const bg=make('UIVisualEffectView').call('initWithEffect:',glassBA(dark));
  bg.call('setFrame:',[0,0,w,h]);bg.setUserInteractionEnabled_(false);
  if(rail&&pref('glass'))bg.call('setAlpha:',0.64);
  view.addSubview_(bg);
  if(pref('glass')){
    const layer=make('UIView').call('initWithFrame:',[0,0,w,h]);
    layer.setBackgroundColor_(color('blackColor').call('colorWithAlphaComponent:',rail?clamp(Number(pref('glassTint')??18),0,100)/100:dark?0.38:0.12));
    layer.setUserInteractionEnabled_(false);view.addSubview_(layer);
    const edge=make('UIView').call('initWithFrame:',[w*0.20,2,w*0.6,1]);
    edge.setBackgroundColor_(color('whiteColor').call('colorWithAlphaComponent:',0.55));view.addSubview_(edge);
  }
}
function iconBA(id){
  try{const img=iconOf(id);if(!img)return null;
    const dim=img.call('size');if(Array.isArray(dim)&&(!(dim[0]>0)||!(dim[1]>0)))return null;
    return img;
  }catch(e){return null;}
}
function pageBA(items,n,count){
  const out=[],start=n*count;
  let index=0;
  for(const item of items){
    if(item.ok===false)continue;
    if(item.ok&&index<start){index++;continue;}
    const image=iconBA(item.id);item.ok=!!image;
    if(!image||index++<start)continue;
    out.push({id:item.id,title:item.title,image});if(out.length>count)break;
  }
  return out;
}
function visibleBA(a){
  if(!/^com[.]apple[.]/i.test(a.id)||pref('showSystemBA'))return true;
  const key=a.id.slice(10).toLowerCase();
  if(/^(amsuiauthenticat|appdeletion|appdistribution|applecashsticker|appprotection|appsso|askto|assistivetouch|appclip|screenshot|clipview)/i.test(a.title.replace(/ /g,''))||/^(ảnh màn hình|assistivetouch|app clip)$/i.test(a.title.trim()))return false;
  if(/(uihost|uiservice|viewservice|authenticationui|extension|stickerpack|screenshotservices|screenshotshell|appclip|assistivetouch|.service$|.remoteui$)/i.test(key))return false;
  const normal='appstore appleaccount applebooks applestore applemeasure applepodcasts applewallet audiobooks books bridge calculator calendar camera classroom clips clock compass contacts developer facetime files findmy findmyfriends fitness freeform garageband garagebandios health home ibooks imovie invites itunesu itunesstore journal keynote magnifier mail maps measure messages mobileaddressbook mobilecal mobilemail mobileme.fmf1 mobileme.fmip1 mobilenotes mobilephone mobilesafari mobileslideshow mobilesms mobilestocks mobiletimer music news notes numbers pages passbook passwords phone photos podcasts preferences preview reminders safari shortcuts siri stocks support tips translate tv videos voicememos wallet watch weather workoutroutes workout passwordsapp writingtools playgrounds swiftplaygrounds passwords.passwords games imageplayground musicclassical classical passwordsmanager business essentials appleconfigurator remote tvremote itunesremotex shazam testflight mobilekeychain applepasswords apple-store'.split(' ');
  return normal.includes(key)||/^(iwork[.](keynote|pages|numbers)|appleaccount[.]support|apple[.]support|appledeveloper|store[.]jolly|mobilegarageband|facetime[.]audio|applemusicclassical|applejournal|appleinvites|mobileipod|mobilebackup|appleseed|passwords[.]ios|applewallet|healthapp|mobiletimer-worldclock|fitnessplus|appletv|apple-support)$/i.test(key);
}
function slideBA(r,b){
  if(b.settling)return;
  const phase=r.state(),delta=r.call('translationInView:',ui.backdrop),dx=delta[0],dy=delta[1];
  if(!b.sliding&&(Math.abs(dx)<5||Math.abs(dx)<Math.abs(dy)))return;
  b.sliding=true;
  const dir=dx<0?1:-1,next=b.page+dir,ok=next>=0&&next<b.pages;
  const dist=ok?clamp(dx,-b.width,b.width):Math.sign(dx)*Math.min(35,Math.abs(dx)*0.18);
  if(b.neighbor&&b.dir!==dir){b.neighbor.removeFromSuperview();b.neighbor=null;}
  if(ok&&!b.neighbor){b.dir=dir;b.neighbor=b.preview(next);}
  function shift(x){
    b.grid.call('setTransform:',[1,0,0,1,x,0]);
    if(b.neighbor)b.neighbor.call('setTransform:',[1,0,0,1,x+dir*b.width,0]);
  }
  shift(dist);
  if(phase<3)return;
  const velocity=r.call('velocityInView:',ui.backdrop)[0];
  const flip=phase===3&&ok&&(Math.abs(dx)>b.width*0.26||(-dir*velocity>380&&Math.abs(dx)>10));
  b.settling=true;
  animate(0.23,2,()=>shift(flip?-dir*b.width:0));
  after(0.24,()=>{
    if(board!==b)return;
    if(flip){tick();panelBA(b.mode,next);return;}
    if(b.neighbor)b.neighbor.removeFromSuperview();
    b.neighbor=null;b.settling=false;b.sliding=false;
  });
}
function swipePageBA(r){
  if(board&&board.mode==='edit')return slideBA(r,board);
  if(r.state()!==3||!board||board.sort)return;
  const delta=r.call('translationInView:',ui.backdrop), b=board;
  const dx=delta[0],dy=delta[1],v=b.mode==='fav'&&Math.abs(dy)>Math.abs(dx)?dy:dx;
  if(Math.abs(v)<26||(b.mode!=='fav'&&Math.abs(dx)<Math.abs(dy)))return;
  if(b.turn)return b.turn(v<0?1:-1);
  const target=b.page+(v<0?1:-1);
  if(target>=0&&target<b.pages){tick();panelBA(b.mode,target);}
}
function foldBA(s){return String(s).toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/đ/g,'d').replace(/[^a-z0-9]/g,'');}
function matchBA(items,query){
  const q=foldBA(query);if(!q)return items;
  const groups=[[],[],[],[]];
  for(const a of items){const n=a.fold||(a.fold=foldBA(a.title));
    const rank=n===q?0:n.startsWith(q)?1:n.includes(q)?2:foldBA(a.id).includes(q)?3:-1;
    if(rank>=0)groups[rank].push(a);
  }
  return groups[0].concat(groups[1],groups[2],groups[3]);
}
function searchBA(){
  if(!ui||ui.hidden||open||!on)return;
  dismissBA();clearRailBA();++idleId;setNubbed(false);
  const items=choicesBA().filter(visibleBA),fav=selectedBA();
  const width=Math.min(W-16,412),cols=4,cw=(width-12)/cols;
  const kh=clamp(Math.floor((H-340)/4),36,46),rh=clamp(Math.floor((H-246-4*kh)/2),64,86);
  const height=136+rh*2+4*kh,x=(W-width)/2,y=Math.max(48,(H-height)/2),d=Math.min(cw-12,rh-23,58);
  const view=make('UIView').call('initWithFrame:',[x,y,width,height]),hits=[];
  view.setUserInteractionEnabled_(false);view.setClipsToBounds_(true);view.layer().call('setCornerRadius:',26);
  const b=board={view,x,y,hits,mode:'search'};
  surfaceBA(view,width,height,true);
  function label(text,l,t,w,h,pt,tint){
    const a=make('UILabel').call('initWithFrame:',[l,t,w,h]);a.setText_(text);a.setTextAlignment_(1);
    a.setFont_(cls('UIFont').call('systemFontOfSize:',pt));a.setTextColor_(color(tint||'whiteColor'));
    a.setAdjustsFontSizeToFitWidth_(true);a.call('setMinimumScaleFactor:',0.72);view.addSubview_(a);return a;
  }
  function rounded(l,t,w,h,alpha){const a=make('UIView').call('initWithFrame:',[l,t,w,h]);a.setBackgroundColor_(color('whiteColor').call('colorWithAlphaComponent:',alpha));a.layer().call('setCornerRadius:',9);view.addSubview_(a);}
  let q='',page=0,found=items,list=[],more=false;
  label('Danh sách',5,2,92,43,15,'systemTealColor');hits.push([0,0,98,44,()=>panelBA('edit',0)]);
  label('Tìm ứng dụng',95,2,width-177,43,17);
  label('Xong',width-77,2,73,43,16,'systemTealColor');hits.push([width-80,0,80,44,()=>fav.length?panelBA('fav',0):dismissBA()]);
  rounded(10,45,width-20,37,0.15);
  const field=label('',17,45,width-76,37,17);label('✕',width-56,43,44,40,16);
  hits.push([width-62,44,60,40,()=>change('')]);
  const slots=[];
  for(let i=0;i<8;i++){
    const l=6+i%cols*cw,t=87+Math.floor(i/cols)*rh;
    const icon=make('UIImageView').call('initWithFrame:',[l+(cw-d)/2,t,d,d]);icon.setContentMode_(1);view.addSubview_(icon);
    const title=label('',l+2,t+d,cw-4,19,12),mark=label('',l+cw-26,t,25,22,16);
    slots.push({icon,title,mark});
    hits.push([l,t,cw,rh,()=>{const a=list[i];if(!a)return;
      const j=fav.indexOf(a.id);if(j<0)fav.push(a.id);else fav.splice(j,1);
      state.call('setObject:forKey:',JSON.stringify(fav),baKey);favorites=null;mark.setText_(j<0?'✅':'');tick();}]);
  }
  const nav=87+2*rh,kb=nav+37;
  const prev=label('',4,nav,66,36,20,'systemTealColor'),next=label('',width-70,nav,66,36,20,'systemTealColor'),info=label('',70,nav,width-140,36,13);
  hits.push([0,nav,74,36,()=>{if(page){page--;refreshResults();}}],[width-74,nav,74,36,()=>{if(more){page++;refreshResults();}}]);
  b.turn=dir=>{if((dir>0&&more)||(dir<0&&page)){page+=dir;refreshResults();}};
  function refreshResults(){
    const batch=pageBA(found,page,8);more=batch.length>8;list=batch.slice(0,8);
    field.setText_(q||'Nhập tên không dấu');
    prev.setText_(page?'‹':'');next.setText_(more?'›':'');info.setText_(!list.length?'Không tìm thấy ứng dụng':page||more?'Trang '+(page+1)+' · Vuốt ngang':'Chạm để ghim hoặc bỏ ghim');
    slots.forEach((s,i)=>{const a=list[i];s.icon.setHidden_(!a);if(a)s.icon.setImage_(a.image);s.title.setText_(a?a.title:'');s.mark.setText_(a&&fav.includes(a.id)?'✅':'');});
  }
  function change(text){q=text.slice(0,40);page=0;found=matchBA(items,q);refreshResults();}
  ['1234567890','QWERTYUIOP','ASDFGHJKL','ZXCVBNM⌫'].forEach((line,j)=>{
    const step=(width-14)/(j===3?8:10),offset=(width-line.length*step)/2;
    for(let i=0;i<line.length;i++){
      const c=line[i],l=offset+step*i,t=kb+kh*j;
      rounded(l+1.5,t+2,step-3,kh-5,0.16);label(c,l,t,step,kh-2,17);
      hits.push([l,t,step,kh,()=>change(c==='⌫'?q.slice(0,-1):q+c)]);
    }
  });
  refreshResults();b.pan=gesture('UIPanGestureRecognizer','pan',ui.backdrop);
  ui.backdrop.setBackgroundColor_(color('blackColor').call('colorWithAlphaComponent:',0.26));
  ui.backdrop.addSubview_(view);ui.backdrop.call('setAlpha:',1);ui.handle.setHidden_(true);
}
function panelBA(mode,page){
  if(!on||!ui||open||menu||ui.hidden)return;
  dismissBA();++idleId;setNubbed(false);
  ui.backdrop.setBackgroundColor_(color('blackColor').call('colorWithAlphaComponent:',mode==='fav'?0.08:0.23));
  const edit=mode==='edit', recent=mode==='recent', fav=selectedBA();
  if(mode==='fav')return railBA(fav,page);
  clearRailBA();
  const apps=edit?choicesBA().filter(visibleBA): (recent?quickSwitchApps(true):fav).map(id=>({id,title:appName(id)}));
  const width=Math.min(394,W-40), cols=width>=320?4:3, cw=(width-16)/cols;
  const size=Math.min(cw-10,Number(pref('dockSize'))||58), rh=size+(!edit&&pref('hideLabels')?16:35);
  const per=cols*clamp(Math.floor((H-246-(edit?46:0))/rh),1,4);
  page=Math.max(0,page||0);
  const batch=pageBA(apps,page,per),more=batch.length>per;
  if(!batch.length&&page)return panelBA(mode,page-1);
  const pages=page+1+(more?1:0),list=batch.slice(0,per), height=110+(edit?46:0)+(edit&&(page||more)?per/cols:Math.max(1,Math.ceil(list.length/cols)))*rh;
  const x=(W-width)/2,y=clamp(shownY-height/2,64,H-height-48);
  const view=make('UIView').call('initWithFrame:',[x,y,width,height]);
  view.setUserInteractionEnabled_(false);view.setClipsToBounds_(true);view.layer().call('setCornerRadius:',30);
  const hits=[];
  board={view,x,y,hits,mode,page,pages};++idleId;setNubbed(false);ui.handle.setHidden_(true);
  ui.backdrop.addSubview_(view);ui.backdrop.call('setAlpha:',1);
  surfaceBA(view,width,height,true);
  board.pan=gesture('UIPanGestureRecognizer','pan',ui.backdrop);
  function label(text,rect,pt,tint,parent){
    const l=make('UILabel').call('initWithFrame:',rect);l.setText_(String(text));l.setTextAlignment_(1);
    l.setFont_(cls('UIFont').call('systemFontOfSize:',pt));l.setTextColor_(color(tint||'whiteColor'));
    l.setAdjustsFontSizeToFitWidth_(true);l.call('setMinimumScaleFactor:',0.72);(parent||view).addSubview_(l);
  }
  function button(text,l,t,w,fn){label(text,[l,t,w,46],16,'systemTealColor');hits.push([l,t,w,46,fn]);}
  label(edit?'Chọn ứng dụng':recent?'Gần đây':'Yêu thích',[14,6,width-110,40],19);
  button(edit?'Xong':'+',width-94,3,86,()=>edit&&!fav.some(id=>!!iconBA(id))?dismissBA():panelBA(edit?'fav':'edit',0));
  if(edit){
    const field=make('UIView').call('initWithFrame:',[13,50,width-26,39]);field.layer().call('setCornerRadius:',13);
    field.setBackgroundColor_(color('whiteColor').call('colorWithAlphaComponent:',0.16));view.addSubview_(field);
    label('🔍  Tìm ứng dụng',[14,50,width-28,39],16);hits.push([8,49,width-16,44,searchBA]);
  }
  if(!list.length)label(edit?'Không có ứng dụng có biểu tượng':'Nhấn + để chọn ứng dụng',[12,edit?98:52,width-24,rh],15);
  function makeGrid(items,active){
    const grid=make('UIView').call('initWithFrame:',[0,0,width,height]);
    grid.setUserInteractionEnabled_(false);
    items.forEach((a,i)=>{
    const l=8+i%cols*cw,t=(edit?98:52)+Math.floor(i/cols)*rh;
    const img=make('UIImageView').call('initWithFrame:',[l+(cw-size)/2,t+3,size,size]);
    img.setContentMode_(1);img.setImage_(a.image);grid.addSubview_(img);
    if(!pref('hideLabels')||edit)label(a.title,[l+3,t+size+4,cw-6,rh-size-3],12,null,grid);
    if(edit&&fav.includes(a.id))label('✅',[l+cw-29,t,28,28],19,null,grid);
    if(active)hits.push([l,t,cw,rh,()=>{
      tick();
      if(edit){const next=fav.includes(a.id)?fav.filter(id=>id!==a.id):fav.concat([a.id]);
        state.call('setObject:forKey:',JSON.stringify(next),baKey);favorites=null;panelBA('edit',page);}
      else {dismissBA();chooseBA(a.id);}
    }]);
  });
    view.addSubview_(grid);return grid;
  }
  board.width=width;board.grid=makeGrid(list,true);
  board.preview=n=>makeGrid(pageBA(apps,n,per).slice(0,per),false);
  const bottom=height-51;
  label((page||more)?'Vuốt ngang · Trang '+(page+1):'Chạm ra ngoài để đóng',[6,bottom,width-12,44],14);
}
function hitBA(r){
  if(!board)return close();if(board.closing||board.sort||board.sliding)return;
  const p=r.call('locationInView:',ui.backdrop),a=p[0]-board.x,b=p[1]-board.y;
  for(const [x,y,w,h,fn] of board.hits)if(a>=x&&a<x+w&&b>=y&&b<y+h)return fn();
  closeRailBA();
}
function actionBA(v){
  if(v==='Không làm gì')return;
  if(v==='Chọn ứng dụng'){catalogBA=null;return panelBA('edit',0);}
  if(v==='Mở ứng dụng đã ghim')return chooseBA(pinned);
  if(v==='Thu gọn')return setNubbed(true);
  panelBA(v==='Gần đây'?'recent':'fav',0);
}
let gripTimeBA=0;
function gripActionBA(v){
  gripTimeBA=0;
  if(v==='Tìm ứng dụng'){catalogBA=null;return searchBA();}
  if(v==='Yêu thích'||!v)return panelBA('fav',0);
  if(nubbed&&v!=='Thu gọn')setNubbed(false);
  actionBA(v);
}
function tapBA(){
  if(open)return close();
  if(board)return closeRailBA();
  const one=pref('gripOneBA')||'Yêu thích',two=pref('gripTwoBA')||'Tắt',now=Date.now();
  if(two==='Tắt'||one===two)return gripActionBA(one);
  const token=++pendingTap;
  if(gripTimeBA&&now-gripTimeBA<=300)return gripActionBA(two);
  gripTimeBA=now;
  after(0.31,()=>{if(token===pendingTap&&on&&!open&&!board&&!menu&&!drag&&!ui.hidden)gripActionBA(one);});
}
function runIconBA(app,v){
  if(v==='Không làm gì')return;
  if(v==='Đóng danh sách')return closeRailBA();
  dismissBA();
  if(v==='Chọn ứng dụng'||v==='Gần đây')return actionBA(v);
  chooseBA(app,v==='Toàn màn hình');
}
function iconTapBA(app){
  const b=board,now=Date.now();if(!b||b.sort)return;
  const one=pref('iconOneBA')||'Cửa sổ nổi',two=pref('iconTwoBA')||'Toàn màn hình',token=++pendingTap;
  if(b.waiting===app&&now-lastTap<=300){b.waiting=null;lastTap=0;return runIconBA(app,two);}
  lastTap=now;b.waiting=app;
  after(0.31,()=>{
    if(token!==pendingTap||board!==b||!on||ui.hidden||open||drag||b.sort)return;
    b.waiting=null;lastTap=0;runIconBA(app,one);
  });
}
function railBA(fav,page){
  const signature=JSON.stringify([fav,page||0,shownY,W,H,left(),pref('scaleRail'),pref('glassTint'),pref('dockSize'),pref('hideLabels'),pref('glass')]);
  if(savedRailBA&&savedRailBA.signature===signature){const cached=savedRailBA;savedRailBA=null;return presentRailBA(cached);}
  clearRailBA();
  if(!fav.length)return panelBA('edit',0);
  const base=clamp(Number(pref('dockSize'))||60,44,76);
  const d=base*clamp(Number(pref('scaleRail'))||100,10,100)/100,w=Math.max(52,d+20);
  const showName=!pref('hideLabels'),row=Math.max(44,d+(showName?27:12));
  const room=H-126,cap=Math.max(1,Math.floor((room-54)/row));
  const per=fav.length>cap?Math.max(1,Math.floor((room-144)/row)):cap;
  const pages=Math.ceil(fav.length/per);
  page=clamp(page||0,0,pages-1);
  const images=new Map();
  let ids=fav.slice(page*per,(page+1)*per);
  for(const id of ids)images.set(id,iconBA(id));
  if(ids.some(id=>!images.get(id)))return railBA(fav.filter(id=>!images.has(id)||images.get(id)),page);
  const top=pages>1?51:8;
  const h=top+row*ids.length+46+(pages>1?44:0);
  const x=left()?6:W-w-6,y=clamp(shownY+17-h/2,64,H-h-48);
  const view=make('UIView').call('initWithFrame:',[x,y,w,h]),hits=[];
  view.setUserInteractionEnabled_(false);view.setClipsToBounds_(true);
  const radius=Math.min(w/2,34);
  view.layer().call('setCornerRadius:',radius);
  function block(kind,frame){return make(kind).call('initWithFrame:',frame);}
  function tint(c,a){return color(c).call('colorWithAlphaComponent:',a);}
  const glass=pref('glass');
  view.setBackgroundColor_(tint('whiteColor',glass?0.055:0));
  surfaceBA(view,w,h,true,true);
  const cells=[];
  function caption(title,t,height,pt,parent){
    const l=block('UILabel',[4,t,w-8,height]);l.setText_(String(title));l.setTextAlignment_(1);
    l.setFont_(cls('UIFont').call('systemFontOfSize:',pt));l.setTextColor_(color('whiteColor'));
    l.setAdjustsFontSizeToFitWidth_(true);l.call('setMinimumScaleFactor:',0.7);(parent||view).addSubview_(l);
  }
  function key(title,t,fn){caption(title,t,44,title==='+'?29:15);hits.push([0,t,w,44,fn]);}
  if(pages>1)key('⌃ '+(page+1)+'/'+pages,6,()=>panelBA('fav',(page+pages-1)%pages));
  ids.forEach((id,i)=>{
    const t=top+i*row,cell=block('UIView',[0,t,w,row]),icon=block('UIImageView',[(w-d)/2,(row-d-(showName?18:0))/2,d,d]);
    cells.push(cell);view.addSubview_(cell);
    icon.setContentMode_(1);icon.setImage_(images.get(id));cell.addSubview_(icon);
    if(showName)caption(appName(id),(row+d-18)/2,18,11,cell);
    hits.push([0,t,w,row,()=>iconTapBA(id)]);
  });
  if(pages>1)key('⌄',h-90,()=>panelBA('fav',(page+1)%pages));
  key('+',h-46,()=>{catalogBA=null;panelBA('edit',0);});
  ui.backdrop.addSubview_(view);
  presentRailBA({view,x,y,hits,mode:'fav',page,pages,cells,ids,top,row,per,fav,w,h,signature});
}
'''
    check(not parser.parse(s.encode()).root_node.has_error,'UI syntax')
    p['script']=s
    out=(json.dumps(p,ensure_ascii=False,separators=(',',':'))+'\n').encode()
    h=sha(out)
    dest=OUT/(h+'.json')
    dest.write_bytes(out)
    row={k:v for k,v in p.items() if k not in ('script','prefs')}
    row.update(file=URL+dest.as_posix(),sha256=h)
    doc['packages'].insert(0,row)
    state[key]={}
    print('PullOver Pro Bảo Alvinichi',len(opts),h)

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as d:
        archive=Path(d)/'source.zip'
        sync.get('https://codeload.github.com/007over/jinsb-zh/zip/refs/heads/main',archive)
        with zipfile.ZipFile(archive) as z:build(z)
