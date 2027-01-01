"""Đồng bộ danh mục JinSB. Chỉ đọc JSON, không chạy mã trong các gói."""
import hashlib, json, re, subprocess, sys, tempfile, urllib.request
from functools import lru_cache
from pathlib import Path
BASE = 'https://raw.githubusercontent.com/007over/jinsb-zh/main/'
# Meta NLLB-200 distilled 600M (CC BY-NC 4.0), bản INT8 của luigi000.
MODEL = 'https://huggingface.co/luigi000/nllb-200-distilled-600M-ct2-int8/resolve/309f128a04cc38b0b36d67356c45cc814e2edd8d/'
FIELDS = ('name','description','section','author')
def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()[:24]

def get(url, path):
    subprocess.run(['curl','--proto','=https','--retry','3','--max-time','360','-fsSL',url,'-o',str(path)],check=True)

@lru_cache(None)
def engine():
    subprocess.run([sys.executable,'-m','pip','install','--only-binary=:all:','ctranslate2==4.6.2','sentencepiece==0.2.1','numpy==2.2.6'],check=True)
    import ctranslate2, sentencepiece
    with tempfile.TemporaryDirectory() as folder:
        for file in ('config.json','model.bin','shared_vocabulary.json','sentencepiece.bpe.model'):
            get(MODEL+file,Path(folder)/file)
        return (sentencepiece.SentencePieceProcessor(model_file=folder+'/sentencepiece.bpe.model'),
                ctranslate2.Translator(folder,device='cpu',compute_type='int8',intra_threads=3))

@lru_cache(None)
def translate(s):
    if not s.strip(): return s
    if s in TERMS: return TERMS[s]
    if not re.search('[一-鿿a-zA-Z]',s): return s
    sp,net=engine()
    lang='zho_Hans' if re.search('[一-鿿]',s) else 'eng_Latn'
    pieces=sp.encode(s,out_type=str)
    if len(pieces)>490: raise ValueError('Câu quá dài')
    seq=net.translate_batch([[lang]+pieces+['</s>']],target_prefix=[['vie_Latn']],beam_size=4,max_decoding_length=512)[0].hypotheses[0]
    out=sp.decode(seq[1:]).strip()
    if not out or re.search('[一-鿿]',out): raise ValueError('Cần kiểm tra bản dịch: '+s[:80])
    return out

def render(s):
    parts=re.split(r'(https?://[a-zA-Z0-9./_%#?&=+~-]+|(?<=[。！？])|\n)',s)
    return ' '.join(x if x.startswith(('https://','http://')) else translate(x.strip()) for x in parts if x.strip())

def description(s):
    s=s.split('关键词：')[0].strip()
    clash=re.search(r'（同类「(.*?)」(?:(\d+) 选 1，)?勿同时启用）',s)
    suffix=''
    if clash:
        suffix=' Chỉ bật một gói trong nhóm “'+translate(clash[1])+'”.'
        s=s.replace(clash[0],'')
    elif '勿同时启用' in s: suffix=' Lưu ý xung đột, không bật đồng thời.'
    return ('⚠️ Thử nghiệm. ' if '实验性' in s else '⚠️ Lưu ý. ' if '⚠' in s else '')+render(s)+suffix

def fingerprint(p):
    return {k:digest(p[k]) for k in FIELDS}

def merge(doc,source,state):
    prev={p['id']:p for p in doc['packages']}
    if len(prev)!=len(doc['packages']) or set(prev)!=set(state): raise ValueError('Sai dữ liệu đối chiếu')
    fresh={}
    result=[]
    for p in source['packages']:
        key=p['id']
        if not key or key in fresh or not re.fullmatch(r'packages/[\w.+%-]+\.json(\?v=[a-fA-F0-9]+)?',p['file']) or not re.fullmatch('[a-fA-F0-9]{64}',p['sha256']) or not p['version'] or not p['name'].strip():
            raise ValueError('Dữ liệu nguồn không hợp lệ')
        old=prev.get(key,{})
        stamp=fingerprint(p)
        fresh[key]=stamp
        q=dict(p,file=BASE+p['file'])
        for k in FIELDS:
            v=p[k]
            if stamp[k]==state.get(key,{}).get(k): q[k]=old[k]
            elif (key,k,stamp[k]) in REVIEWED: q[k]=REVIEWED[key,k,stamp[k]]
            elif k=='author': q[k]=v.replace('007over汉化','Bản Trung của 007over')
            elif k=='description': q[k]=description(v)
            elif k=='name': q[k]=' · '.join(render(x) if re.search('[一-鿿]',x) or ' · ' not in v else x for x in v.split(' · '))
            else: q[k]=translate(v)
        if not q['name'].strip(): raise ValueError('Thiếu tên')
        result.append(q)
    missing=set(prev)-set(fresh)
    if len(missing)>max(5,len(prev)//10) or not result: raise ValueError('Nguồn thiếu nhiều gói')
    print('Tổng:',len(result),'Mới:',len(fresh.keys()-prev.keys()),'Đổi phiên bản:',sum(p['id'] in prev and p['version']!=prev[p['id']]['version'] for p in result),'Đã gỡ:',len(missing))
    return dict(doc,packages=result),fresh

def main():
    with tempfile.TemporaryDirectory() as d:
        f=Path(d)/'source.json'
        get(BASE+'repo.json',f)
        source=json.loads(f.read_bytes())
    dst,cache=Path('repo.json'),Path('source-state.json')
    before=json.loads(dst.read_bytes())
    state=json.loads(cache.read_bytes())
    doc,new=merge(before,source,state)
    if doc!=before: dst.write_text(json.dumps(doc,ensure_ascii=False,indent=2)+'\n')
    if new!=state: cache.write_text(json.dumps(new,ensure_ascii=False,indent=1,sort_keys=True)+'\n')

TERMS = {'01 状态栏与灵动岛': '01 Thanh trạng thái và Dynamic Island',
 '02 锁屏与通知': '02 Màn hình khóa và thông báo',
 '03 主屏幕': '03 Màn hình chính',
 '04 程序坞与多任务': '04 Dock và đa nhiệm',
 '05 控制中心': '05 Trung tâm điều khiển',
 '06 应用增强 · Cask 滚动动画': '06 Ứng dụng · Hiệu ứng cuộn Cask',
 '06 应用增强 · 其他应用': '06 Ứng dụng · Các ứng dụng khác',
 '06 应用增强 · 微信': '06 Ứng dụng · WeChat',
 '07 隐私与隐藏': '07 Quyền riêng tư và ẩn nội dung',
 '08 效率与手势': '08 Tiện ích và cử chỉ',
 '09 系统工具': '09 Công cụ hệ thống',
 '10 外观动画': '10 Giao diện và hiệu ứng',
 '11 趣味娱乐': '11 Giải trí',
 '120Hz 高刷': 'Tần số quét 120 Hz',
 'App 资源库': 'Thư viện ứng dụng',
 'AppData 应用数据': 'Dữ liệu ứng dụng AppData',
 'Cask 滚动动画': 'Hiệu ứng cuộn Cask',
 'Dock 布局扩容': 'Bố cục và sức chứa Dock',
 'Dock 背景透明': 'Nền Dock trong suốt',
 'DuoBar 状态栏': 'Thanh trạng thái DuoBar',
 '一键关闭全部': 'Đóng tất cả',
 '动态/视频壁纸': 'Hình nền động và video',
 '动画速度': 'Tốc độ hiệu ứng',
 '双击/敲击锁屏': 'Chạm để khóa',
 '图标名称显隐': 'Hiện hoặc ẩn tên biểu tượng',
 '图标形状/圆角': 'Hình dạng và góc biểu tượng',
 '多任务卡片': 'Thẻ đa nhiệm',
 '小白条/手势条': 'Thanh Home',
 '微信防撤回': 'Giữ tin thu hồi WeChat',
 '控制中心样式': 'Giao diện Trung tâm điều khiển',
 '文件夹样式': 'Kiểu thư mục',
 '灵动岛偏移': 'Di chuyển Dynamic Island',
 '灵动岛常显图片': 'Ảnh luôn hiện trên đảo',
 '状态栏元素隐藏': 'Ẩn mục thanh trạng thái',
 '状态栏时钟日期': 'Ngày giờ thanh trạng thái',
 '电池变色/样式': 'Kiểu và màu pin',
 '相机键动作': 'Nút camera',
 '网速 NetHUD': 'Tốc độ mạng NetHUD',
 '运营商文字': 'Tên nhà mạng',
 '通知样式': 'Kiểu thông báo',
 '锁屏时钟': 'Đồng hồ khóa',
 '隐藏角标': 'Ẩn huy hiệu',
 '飘雪': 'Tuyết rơi'}
REVIEWED = {('com.abs571.fanhuadate', 'description', 'c14e03c96df8d7ae16ba9c64'): 'Đồng hồ ba dòng trên Màn hình khóa, có giây, giờ màu đỏ, ngày tháng, thứ, âm lịch, đếm ngược đến Tết, thời '
                                                                       'tiết và pin. Hỗ trợ âm lịch 1900–2049. Nhập tên thành phố bằng tiếng Anh hoặc phiên âm để lấy thời tiết từ '
                                                                       'Open-Meteo. Chỉ bật một gói trong nhóm đồng hồ khóa.',
 ('com.abs571.fanhuadate', 'name', '4b5cc3330ea9563f7ba064d5'): 'Đồng hồ ba dòng và lịch âm · Fanhua',
 ('com.abs571.iconisland', 'description', 'fbe1062a762f2a07208d083a'): 'Hiển thị thông báo trên Dynamic Island bằng biểu tượng kèm chữ, chỉ biểu tượng hoặc chỉ chữ. Khi thu gọn, '
                                                                       'bên trái là ảnh tin nhắn hoặc biểu cảm, bên phải là ảnh người gửi. Chạm để mở. Chọn nền kính mờ, màu đơn, '
                                                                       'chuyển màu hoặc ảnh tùy chỉnh. Nếu nhập liên kết, ảnh sẽ được tải qua mạng. Mã thông báo của YangJiiii. '
                                                                       'Không bật cùng Notisland.',
 ('com.anitime.lockscreen', 'description', 'f5cc656f3027ffa57799fe35'): 'Nguồn đề xuất. Thay phần giờ bằng các chữ số nhân vật AniTime trên iOS 27.0–27.2.x, giữ lại ngày. Nhóm '
                                                                        '“Đồng hồ khóa” có 17 lựa chọn. Chỉ bật một gói.',
 ('com.custom.sidedock', 'description', '19690122c1c1e9efbcb8f234'): 'Chọn Dock nổi kiểu iPad có ứng dụng gần đây, Thư viện ứng dụng và tự ẩn, hoặc Dock dọc kiểu iPhone Duo. Đặt '
                                                                     'bên trái, bên phải hoặc dưới cùng. Giữ hiệu ứng Liquid Glass trên iOS 27 và tự dời lưới ứng dụng ở chế độ '
                                                                     'dọc. Chỉ bật một gói trong nhóm bố cục Dock.',
 ('com.ginsu.analog', 'description', 'e237907d3c6748dc03fe29d7'): 'Thay đồng hồ số bằng mặt đồng hồ kim. Nhóm “Đồng hồ khóa” có 17 lựa chọn. Chỉ bật một gói.',
 ('com.ginsu.dodo', 'description', 'b1f1613affe59625d78dd921'): 'Di chuyển và định dạng giờ, ngày, ẩn thành phần mặc định và đưa thông báo lên trên. Nhóm “Đồng hồ khóa” có 17 lựa '
                                                                'chọn. Chỉ bật một gói.',
 ('com.houdini27.lockscreenx', 'description', '0d1c42ef3dd3012b8db3cec2'): 'Thử nghiệm. Thu phóng đồng hồ và ẩn ngày hoặc giờ. Nhóm “Đồng hồ khóa” có 17 lựa chọn. Chỉ bật một '
                                                                           'gói.',
 ('com.jbjfnb666.dualclock', 'description', '8722a44f077cb11cff57c185'): 'Hiện giờ địa phương thứ hai trong ô nhỏ dưới đồng hồ chính. Nhóm “Đồng hồ khóa” có 17 lựa chọn. Chỉ bật '
                                                                         'một gói.',
 ('com.jbjfnb666.events', 'description', '5a40aa65209f0f1c714281f4'): 'Hiện ô thông tin hôm nay dưới ngày trên Màn hình khóa. Nhóm “Đồng hồ khóa” có 17 lựa chọn. Chỉ bật một gói.',
 ('com.jbjfnb666.glow', 'description', 'd36eaca27150c66448ef53df'): 'Thêm ánh sáng màu dịu quanh giờ trên Màn hình khóa. Nhóm “Đồng hồ khóa” có 17 lựa chọn. Chỉ bật một gói.',
 ('com.jbjfnb666.legibilly', 'description', 'f055f68ce6d9d27468e885b7'): 'Đổi màu nhãn ngày trên Màn hình khóa. Nhóm “Đồng hồ khóa” có 17 lựa chọn. Chỉ bật một gói.',
 ('com.jxyytf.zeppelin', 'description', '43fa58629e9de87055618e31'): 'Thêm chữ hoặc emoji cạnh đồng hồ, hoặc chỉ đổi màu thanh trạng thái. Hỗ trợ chuyển màu, đổi vạch sóng thành '
                                                                     'tim, sao hoặc chấm và luân phiên hiển thị ngày hoặc bài hát.',
 ('com.lober26.anitime', 'description', 'c2246582d12f7d309ea30db0'): 'Chỉnh cỡ, vị trí và tốc độ chuyển động của giờ, phút, giây. Giữ JinSB chạy nền để giờ tiếp tục cập nhật. '
                                                                     'Nhóm “Đồng hồ khóa” có 17 lựa chọn. Chỉ bật một gói.',
 ('com.mrp0tat00.timemover', 'description', '5657463b41684d714e091642'): 'Tùy ý đổi vị trí và kích thước đồng hồ khóa. Nhóm “Đồng hồ khóa” có 17 lựa chọn. Chỉ bật một gói.',
 ('com.skylo.lunajin', 'description', '035af0bf23a81aae22db05c1'): 'Tách riêng ngày, giờ và mức pin trên Màn hình khóa. Nhóm “Đồng hồ khóa” có 17 lựa chọn. Chỉ bật một gói.',
 ('com.tr3tol.flexclock.jinsb', 'description', 'f0cf95851cb492ef31483f14'): 'Thử nghiệm. Thay chữ số bằng hình động, hỗ trợ gói PNG riêng. Bản thử cho iOS 27.0.1. Nhóm “Đồng hồ '
                                                                            'khóa” có 17 lựa chọn. Chỉ bật một gói.',
 ('fr.perso.horloge', 'description', '6d1003a67f3bf07a71504fd2'): 'Hiện ngày tiếng Trung, giờ và mức pin theo phong cách Lunajin. Nhóm “Đồng hồ khóa” có 17 lựa chọn. Chỉ bật một '
                                                                  'gói.',
 ('hvrizxn.animeclock', 'description', 'a7857865b9a007e27b4ec886'): 'Lưu ý. Dùng bộ hẹn giờ riêng để cập nhật mỗi giây. Nhóm “Đồng hồ khóa” có 17 lựa chọn. Chỉ bật một gói.',
 ('io.github.mattisklein.dawn.display', 'description', '78d83fc66eecada923d5f0f9'): 'Chọn mẫu có sẵn hoặc tùy chỉnh giờ, ngày, pin và giờ thông báo. Dành cho iPhone xoay dọc. '
                                                                                    'Nhóm “Đồng hồ khóa” có 17 lựa chọn. Chỉ bật một gói.',
 ('local.clockline.time', 'description', 'f562f4bee02df2ea6f369cec'): 'Tám mẫu đồng hồ, gồm mẫu chữ viết tay Autograph. Chỉnh chiều cao hoặc chọn một trong mười phông iPhone. '
                                                                      'Nhóm “Đồng hồ khóa” có 17 lựa chọn. Chỉ bật một gói.',
 ('my.source.islandlyrics', 'description', '2462c83ec053a5ae5b204ad3'): 'Hiển thị lời bài hát trên Dynamic Island. Bản 0.38.0 quét lời ngay khi bố cục thay đổi và bổ sung chẩn '
                                                                        'đoán. Độ trong suốt từ 0 (đục nhất) đến 100 (trong suốt hoàn toàn). Không bật cùng bản F1Z.'}
if __name__ == "__main__": main()
