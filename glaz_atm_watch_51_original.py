"""ATM Watch 5.1 / Engineer_RedEye • Windows x64, Python 3.14, стандартная библиотека."""
import ctypes as C
import csv, multiprocessing as mp, re, sys, time, uuid, os
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

P,I,U,S=C.c_void_p,C.c_int32,C.c_uint32,C.c_uint16
GUID=C.c_ubyte*16

def guid(value):
    return GUID.from_buffer_copy(uuid.UUID(value).bytes_le)

class TypeHead(C.Structure):
    _fields_=[('iid',GUID),('locale',U),('reserved',U),('ctor',I),('dtor',I),
              ('schema',P),('size',U),('kind',I),('n',S)]

class FuncHead(C.Structure):
    _fields_=[('member',I),('codes',P),('params',P),('kind',I),('invoke',I),
              ('convention',I),('n',S),('optional',S),('offset',S)]

class Variant(C.Structure):
    _fields_=[('vt',S),('pad',S*3),('value',C.c_longlong),('extra',C.c_longlong)]

def check(hr):
    if hr<0:
        raise RuntimeError('Windows UI Automation • 0x%08X'%(hr & 0xffffffff))

class Com:
    def __init__(self,p):
        self.p=p.value if isinstance(p,P) else p
        if not self.p:raise RuntimeError('Windows не вернула запрошенный элемент.')
        self.v=C.cast(self.p,C.POINTER(C.POINTER(P))).contents
    def __del__(self):
        if getattr(self,'p',None):
            self.call(2,U,())
            self.p=None
    def call(self,index,ret,sig,*args):
        return C.WINFUNCTYPE(ret,P,*sig)(self.v[index])(self.p,*args)
    def out(self,index,sig=(),args=(),typ=P):
        res=typ()
        check(self.call(index,I,sig+(P,),*args,C.byref(res)))
        return res

def bstr(ptr):
    if not ptr.value:return ''
    try:return C.wstring_at(ptr)
    finally:oleaut.SysFreeString(ptr)

def load_interfaces():
    # Resolve the installed Windows SDK interface layout from its type library.
    needed={'IUIAutomation','IUIAutomationElement','IUIAutomationElementArray',
            'IUIAutomationInvokePattern','IUIAutomationTogglePattern','IUIAutomationGridPattern',
            'IUIAutomationSelectionItemPattern','IUIAutomationSelectionPattern'}
    dll=str(Path(os.environ['SystemRoot'])/'System32'/'UIAutomationCore.dll')
    p=P()
    oleaut.LoadTypeLibEx.argtypes=(C.c_wchar_p,I,P)
    check(oleaut.LoadTypeLibEx(dll,2,C.byref(p)))
    lib=Com(p)
    found={}
    for j in range(lib.call(3,U,())):
        title=P()
        check(lib.call(9,I,(I,P,P,P,P),j,C.byref(title),None,None,None))
        name=bstr(title)
        if name not in needed:continue
        info=Com(lib.out(4,(U,),(j,)))
        attr=info.out(3)
        try:
            head=TypeHead.from_address(attr.value)
            iid=GUID.from_buffer_copy(head.iid)
            count=head.n
        finally:info.call(19,None,(P,),attr)
        funcs={}
        if count>512:raise RuntimeError('Неожиданный формат системной библиотеки.')
        for k in range(count):
            ptr=info.out(5,(U,),(k,))
            try:
                desc=FuncHead.from_address(ptr.value)
                length=U()
                title=P()
                check(info.call(7,I,(I,P,U,P),desc.member,C.byref(title),1,C.byref(length)))
                method=bstr(title)
                if desc.invoke in (1,2):
                    funcs[method.removeprefix('get_')]=(desc.offset//C.sizeof(P),desc.n)
            finally:info.call(20,None,(P,),ptr)
        found[name]=(iid,funcs)
    if needed-found.keys():raise RuntimeError('Недоступен интерфейс '+sorted(needed-found.keys())[0])
    return found

class Node(Com):
    def __init__(self,ptr,kind='Element'):
        super().__init__(ptr)
        self.kind=kind
        self.methods=interfaces['IUIAutomation'+kind][1]
    def get(self,name,*args,typ=P):
        entry=self.methods.get(name)
        if not entry:raise RuntimeError('В Windows отсутствует метод '+self.kind+'.'+name)
        idx,n=entry
        if idx<3 or n!=len(args)+int(typ is not None):
            raise RuntimeError('Не совпала сигнатура '+self.kind+'.'+name)
        sig=tuple(type(a) for a in args)
        if typ is None:
            check(self.call(idx,I,sig,*args))
            return
        return self.out(idx,sig,args,typ)
    def num(self,name):
        return self.get(name,typ=I).value
    def text(self):
        return ' '.join(bstr(self.get('CurrentName')).split())
    def pattern(self,name):
        ids={'Invoke':10000,'Selection':10001,'Grid':10006,'SelectionItem':10010,'Toggle':10015}
        kind=name+'Pattern'
        iid=interfaces['IUIAutomation'+kind][0]
        p=self.get('GetCurrentPatternAs',I(ids[name]),P(C.addressof(iid)))
        if not p.value:raise RuntimeError('Firefox не предоставляет '+name+'.')
        return Node(p,kind)
    def find(self,control):
        variant=Variant(vt=3,value=control)
        cond=Com(api.get('CreatePropertyCondition',I(30003),variant))
        arr=Node(self.get('FindAll',I(4),P(cond.p)),'ElementArray')
        return [Node(arr.get('GetElement',I(i))) for i in range(arr.num('Length'))]
    def content(self):
        txt=self.text()
        if txt:return txt
        for kind in (50020,50005):
            items=self.find(kind)
            if items:return ' '.join(x.text() for x in items).strip()
        return ''

def start_api():
    global api,interfaces,oleaut
    oleaut=C.WinDLL('oleaut32')
    oleaut.SysFreeString.argtypes=[P]
    oleaut.SysFreeString.restype=None
    interfaces=load_interfaces()
    client=guid('ff48dba4-60ef-4201-aa87-54103eef594e')
    iid=interfaces['IUIAutomation'][0]
    ptr=P()
    ole.CoCreateInstance.argtypes=(P,P,U,P,P)
    check(ole.CoCreateInstance(C.byref(client),None,1,C.byref(iid),C.byref(ptr)))
    api=Node(ptr,'')
    if api.methods.get('CreatePropertyCondition')!=(23,3):
        raise RuntimeError('Системная библиотека UI Automation отличается от ожидаемой.')

def windows():
    user=C.WinDLL('user32')
    kernel=C.WinDLL('kernel32')
    user.IsWindowVisible.argtypes=(P,)
    user.GetClassNameW.argtypes=(P,C.c_wchar_p,I)
    user.GetWindowThreadProcessId.argtypes=(P,P)
    kernel.OpenProcess.restype=P
    kernel.QueryFullProcessImageNameW.argtypes=(P,U,C.c_wchar_p,P)
    kernel.CloseHandle.argtypes=(P,)
    handles=[]
    @C.WINFUNCTYPE(I,P,P)
    def visit(hwnd,_):
        buf=C.create_unicode_buffer(1024)
        if user.IsWindowVisible(hwnd) and user.GetClassNameW(hwnd,buf,len(buf)) and buf.value=='MozillaWindowClass':
            pid=U()
            user.GetWindowThreadProcessId(hwnd,C.byref(pid))
            h=kernel.OpenProcess(0x1000,0,pid)
            if h:
                try:
                    size=U(len(buf))
                    if kernel.QueryFullProcessImageNameW(h,0,buf,C.byref(size)) and Path(buf.value).name.lower()=='firefox.exe':
                        handles.append(hwnd)
                finally:kernel.CloseHandle(h)
        return 1
    user.EnumWindows(visit,None)
    return handles

def unique(nodes,label):
    if len(nodes)!=1:
        raise RuntimeError(f'Элемент «{label}» — найдено {len(nodes)}. Нужен один.')
    return nodes[0]

def named(nodes,label):
    return unique([n for n in nodes if n.text().casefold()==label.casefold()],label)

def locate():
    handles=windows()
    if not handles:raise RuntimeError('Не видно окна Firefox. Откройте его в этом же сеансе Windows.')
    docs=[]
    for hwnd in handles:
        win=Node(api.get('ElementFromHandle',P(hwnd)))
        for d in win.find(50030):
            opts={e.text().upper() for e in d.find(50007)}
            if 'BR100 GRG' in opts:
                docs.append((len(opts.intersection(GROUPS)),hwnd,d))
    if not docs:raise RuntimeError('Firefox найден. Не видно списка с BR100 GRG. Откройте вкладку мониторинга и раскройте фильтры.')
    count,hwnd,d=unique(docs,'документ Firefox с группами')
    if count!=len(GROUPS):raise RuntimeError(f'Windows видит только {count}/{len(GROUPS)} групп. Поиск не запускался.')
    return hwnd,d

def label(e):
    s=re.sub(r'[\u00ad\u200b-\u200f\ufeff]','',e.text()).casefold()
    return ' '.join(s.replace('ё','е').split()).strip(' :*….')

OPEN={'открыт','открытые','открыто','open','открыт, open','открыт (open)'}
OTHER={'закрыт','закрытые','не работает','неизвестный','картридер','модуль шифрования',
       'печать журнала','печать чеков','кассеты диспенсера'}

def box_state(box):
    return box.pattern('Toggle').num('CurrentToggleState')

def options_panel(d):
    filters={}
    for e in d.find(50002):
        key=label(e)
        if key in OPEN:key='открыт'
        if key in OTHER or key in ('открыт','диспенсер'):
            filters.setdefault(key,[]).append(e)
    return filters

def check_status(boxes,required=False):
    for name in OTHER:
        for e in boxes.get(name,[]):
            if box_state(e)!=0:raise RuntimeError('Уберите лишний фильтр «'+name+'».')
    opened=boxes.get('открыт',[])
    if not opened:
        if required:raise RuntimeError('Статус «Открыт» не виден. Раскройте дополнительные фильтры.')
        return False
    if box_state(unique(opened,'Открыт'))!=1:
        raise RuntimeError('Статус «Открыт» не выбран. Отметьте его в SmartVista.')
    return True

def group_selected(d,g):
    item=named(d.find(50007),g).pattern('SelectionItem')
    if not item.num('CurrentIsSelected'):raise RuntimeError('SmartVista не подтвердила выбор '+g+'.')
    container=Node(item.get('CurrentSelectionContainer'))
    selection=Node(container.pattern('Selection').get('GetCurrentSelection'),'ElementArray')
    if selection.num('Length')!=1:raise RuntimeError('В списке выбрано несколько групп.')

def fresh_doc(hwnd):
    win=Node(api.get('ElementFromHandle',P(hwnd)))
    docs=[d for d in win.find(50030) if set(GROUPS)<={e.text().upper() for e in d.find(50007)}]
    return unique(docs,'мониторинг в исходном окне Firefox')

class Page:
    def __init__(self,hwnd,d):
        self.hwnd=hwnd
        self.d=d
        self.auto_expand=False
        self.checked=False
        self.row_check=False
    def retry(self,where,read,attempts=8):
        reason='Страница обновляется.'
        for attempt in range(attempts):
            try:
                if attempt in (2,5):self.d=fresh_doc(self.hwnd)
                return read(self.d)
            except RuntimeError as exc:
                reason=str(exc)
                if attempt+1<attempts:time.sleep(.45)
        raise RuntimeError(where+' — '+reason)
    def panel(self,where,initial=False):
        expanded=False
        hidden=0
        def get(d):
            nonlocal expanded,hidden
            boxes=options_panel(d)
            if not boxes.get('диспенсер') and not boxes.get('открыт'):
                hidden+=1
                if hidden>=2 and not expanded and (not initial or self.auto_expand):
                    controls=[e for e in d.find(50000)+d.find(50005)
                        if re.sub(r'^[+›»▷▶▼\s]+|[+›»▷▶▼\s]+$','',label(e)) in ('дополнительные фильтры','показать дополнительные фильтры','доп. фильтры')]
                    if len(controls)==1 and controls[0].num('CurrentIsEnabled'):
                        expanded=True
                        controls[0].pattern('Invoke').get('Invoke',typ=None)
                raise RuntimeError('Панель фильтров скрыта. Нужна кнопка «Дополнительные фильтры».')
            visible=check_status(boxes,required=initial or not self.checked)
            if visible:
                self.checked=True
                self.status_box=boxes['открыт'][0]
            disp=unique(boxes.get('диспенсер',[]),'Диспенсер')
            return disp,visible
        return self.retry(where,get)
    def prepare(self,g,disp):
        if not disp:
            item=self.retry('Список групп',lambda d:named(d.find(50007),g).pattern('SelectionItem'))
            item.get('Select',typ=None)
            time.sleep(.45)
        self.retry('После выбора группы',lambda d:group_selected(d,g))
        box,_=self.panel('После выбора группы')
        state=box_state(box)
        if state not in (0,1):raise RuntimeError('Неопределённое состояние фильтра «Диспенсер».')
        if state!=int(disp):
            box.pattern('Toggle').get('Toggle',typ=None)
            time.sleep(.4)
        def ready(d):
            group_selected(d,g)
            boxes=options_panel(d)
            visible=check_status(boxes)
            target=unique(boxes.get('диспенсер',[]),'Диспенсер')
            if box_state(target)!=int(disp):raise RuntimeError('Не применился фильтр «Диспенсер».')
            btn=named(d.find(50000),'Поиск')
            if not btn.num('CurrentIsEnabled'):raise RuntimeError('Кнопка «Поиск» недоступна.')
            if not visible and getattr(self,'status_box',None) is not None:
                try:
                    if label(self.status_box) in OPEN and box_state(self.status_box)==1:
                        visible=True
                except RuntimeError:pass
            self.row_check=not visible
            return btn
        return self.retry('Перед поиском',ready)
    def read_result(self,g,disp):
        d=self.d
        group_selected(d,g)
        boxes=options_panel(d)
        visible=check_status(boxes)
        if boxes.get('диспенсер') and box_state(unique(boxes['диспенсер'],'Диспенсер'))!=int(disp):
            raise RuntimeError('После поиска изменился фильтр «Диспенсер».')
        # The panel may be collapsed after submission. Do not toggle status or
        # require its label to appear again when the query was already verified.
        return snapshot(d,not disp,self.row_check and not visible)

def is_open(s):
    return re.sub(r'\s+',' ',s.casefold().strip(' []()')).strip() in OPEN


def money(raw):
    s=' '.join(str(raw).replace('\u200b','').split())
    s=re.sub(r'\[\s*Средняя скорость[^\]]*\]', ' ',s,flags=re.I)
    s=re.sub(r'^\s*Средняя скорость[^\]]*?за последние\s+\d+\s+дн(?:ей|я)\s*[:;]?\s*','',s,flags=re.I)
    s=re.sub(r'\s*Средняя скорость.*?за последние\s+\d+\s+дн(?:ей|я)\s*$','',s,flags=re.I)
    s=re.sub(r'(?i)\bBYN\b','',s).strip(" []():ℹⓘ")
    s=re.sub(r"(?<=\d)\s*['’‘ʼ′`´]\s*(?=\d)","'",s)
    if re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:[ '][0-9]{3})+)[.,][0-9]{2}",s):
        s=s.replace("'","").replace(' ','').replace(',','.')
        if s=='0.00' or re.search('[1-9]',s):return s
    return ''

def read_byn(cell):
    if not cell:return ''
    raw=cell.content()
    normal=money(raw)
    if normal:return normal
    if not hasattr(cell,'find'):return raw
    parts=[n.text() for n in cell.find(50020)]
    parts=[p for p in parts if p.strip()]
    joined=' '.join(parts)
    normal=money(joined)
    if normal and (not raw or not re.search(r'\d',str(raw)) or re.fullmatch(r'\[Средняя скорость[^\]]*\]',raw,re.I)):
        return normal
    if not raw and not parts:
        return ''
    return 'неясно'


def table_data(grid,amounts,require_status=False):
    nr=grid.num('CurrentRowCount')
    nc=grid.num('CurrentColumnCount')
    if not (1<=nc<=180 and 1<=nr<=5000):return
    def cell(r,c):
        ptr=grid.get('GetItem',I(r),I(c))
        return Node(ptr) if ptr.value else None
    tid=byn=total=anchor=None
    for r in range(min(nr,5)):
        for j in range(nc):
            item=cell(r,j)
            if item is None:continue
            s=item.content().upper()
            match=re.search(r'ВЫБРАНО\s*:?\s*(\d+)\s*(?:ATM|АТМ)',s)
            if match:
                total=int(match[1])
                anchor=item
            key=re.sub(r'[\s()▲▼↕]','',s)
            if key in ('TIDPID','TID'):tid=j
            if key=='BYNТЕКУЩЕЕ':byn=j
        if tid is not None and (not amounts or byn is not None):break
    else:return
    if amounts and byn<=tid:raise RuntimeError('Не совпадает порядок столбцов.')
    rows={}
    for line in range(r+1,nr):
        entry=cell(line,tid)
        if not entry:continue
        m=re.fullmatch(r'(ATM[0-9]+)(?:\s*\(\s*[0-9]+\s*\))?',entry.content().upper())
        if not m:continue
        if require_status:
            statuses=[]
            for k in range(tid):
                status=cell(line,k)
                if status:statuses.append(status.content())
            if not any(is_open(t) for t in statuses):
                raise RuntimeError('Статус не виден ни в фильтрах, ни в строке таблицы. Строки не добавлены.')
        num=m[1]
        if num in rows:raise RuntimeError('Повтор TID в таблице.')
        if not rows:anchor=entry
        value=cell(line,byn) if amounts else None
        rows[num]=read_byn(value)
    return rows,total,anchor

class NoResultShape(RuntimeError):
    """No unambiguous count or result rows on this page."""

def no_grid(d,amounts,require_status):
    counts=[]
    notices=[]
    links={}
    for el in d.find(50005):
        m=re.fullmatch(r'(ATM[0-9]+)(?:\s*\(\s*[0-9]+\s*\))?',el.text().upper())
        if m:
            if m[1] in links:raise NoResultShape('Номер встречается несколько раз.')
            links[m[1]]=el
    for el in d.find(50020)+d.find(50034):
        name=label(el)
        m=re.fullmatch(r'(?:выбрано|найдено)\s*:?\s*(\d+)\s*(?:atm|атм|банкоматов)',name)
        if m:counts.append((int(m[1]),el))
        if name in ('банкоматы не найдены','банкоматы отсутствуют','нет банкоматов',
                    'по заданным критериям банкоматы не найдены','не найдено ни одного банкомата',
                    'по вашему запросу ничего не найдено','нет данных для отображения',
                    'нет записей для отображения','no records found','no data available in table'):
            notices.append(el)
    if len({c for c,_ in counts})>1:raise NoResultShape('Противоречивые счётчики выдачи.')
    n=counts[0][0] if counts else None
    if not links and (n==0 or (n is None and notices)):
        return {},(counts[0][1] if counts else notices[0])
    if not amounts and not require_status and links and n==len(links) and not notices:
        return dict.fromkeys(links,''),next(iter(links.values()))
    if not amounts:
        raise NoResultShape('Нет подтверждённого списка TID или явного признака пустой выдачи.')
    if not links and n is None:raise NoResultShape('Нет таблицы и подтверждения пустой выдачи.')
    raise RuntimeError('Не удалось прочитать столбцы TID (PID) и BYN (текущее).')


def snapshot(d,amounts,require_status=False):
    candidates=[]
    tables=d.find(50036)+d.find(50028)
    for el in tables:
        try:grid=el.pattern('Grid')
        except RuntimeError:continue
        data=table_data(grid,amounts,require_status)
        if data is not None:candidates.append(data)
    if not candidates:return no_grid(d,amounts,require_status)
    rows,total,anchor=unique(candidates,'таблица банкоматов')
    if total is None:
        counters=[]
        for el in d.find(50020):
            m=re.search(r'ВЫБРАНО\s*:?\s*(\d+)\s*(?:ATM|АТМ)',el.text().upper())
            if m:counters.append((int(m[1]),el))
        if not counters and not rows:return no_grid(d,amounts,require_status)
        if not counters and not amounts:raise NoResultShape('Не виден счётчик выборки диспенсера.')
        total,counter=unique(counters,'счётчик Выбрано … ATM')
        if anchor is None:anchor=counter
    if total!=len(rows):raise RuntimeError(f'В SmartVista {total} ATM, прочитано {len(rows)}. Неполная таблица.')
    return rows,anchor

def changed(old,new):
    if old[0].keys()!=new[0].keys():return True
    try:return not api.get('CompareElements',P(old[1].p),P(new[1].p),typ=I).value
    except RuntimeError as exc:
        if '80040201' in str(exc):return True
        raise

def search(page,g,disp,old):
    button=page.prepare(g,disp)
    old_doc=page.d
    if label(button)!='поиск':raise RuntimeError('Подпись кнопки поиска изменилась.')
    button.pattern('Invoke').get('Invoke',typ=None)
    time.sleep(1.3)
    deadline=time.monotonic()+24
    reason='Не удалось подтвердить обновление таблицы.'
    errors=0
    empty_reads=0
    while time.monotonic()<deadline:
        try:
            page.d=fresh_doc(page.hwnd)
            a=page.read_result(g,disp)
            if changed(old,a) or changed(({},old_doc),({},page.d)):

                time.sleep(.85 if a[0] else 1.5)
                page.d=fresh_doc(page.hwnd)
                b=page.read_result(g,disp)
                if a[0]==b[0]:return b
            reason='Строки совпали с предыдущей выдачей. Обновление таблицы не подтверждено.'
        except NoResultShape as exc:
            empty_reads+=1
            reason=str(exc)
            if empty_reads>=5:raise
        except RuntimeError as exc:
            errors+=1
            reason=str(exc)
            if errors in (2,5,9):
                try:page.d=fresh_doc(page.hwnd)
                except RuntimeError:pass
        time.sleep(.6)
    raise RuntimeError('После нажатия «Поиск» — '+reason)

GROUPS = [f'BR{n} {model}' for n in (100,200,300,400,500,700)
          for model in ('GRG','NCR','WIN')]
GROUPS += ["BR795 DIEBOLD", "BR795 GRG", "BR795 NCR", "BR795 WIN", "BR795 WIN RCY"]
HEAD = ('Группа','Банкомат','Причина')

def analyse(g, opened, down, seen):
    if g not in GROUPS or not isinstance(opened,dict) or not isinstance(down,list):
        raise ValueError('Неожиданный формат ответа Windows.')
    if seen.intersection(opened):
        raise ValueError('Один TID попал в разные группы. Проверьте применение фильтров.')
    if not set(down).issubset(opened):
        raise ValueError('Результаты двух поисков расходятся. Состав открытых ATM изменился.')
    rows,unknown=[],0
    for tid,raw in sorted(opened.items()):
        if not re.fullmatch(r'ATM[0-9]+',tid):
            raise ValueError('Не распознан номер терминала.')
        amount=money(raw)
        reasons=[]
        if tid in down:
            reasons.append('Dispenser Down')
        if re.fullmatch(r'0[.,]00',amount):
            reasons.append('BYN 0.00 (нет денег)')
        elif not amount:
            unknown+=1
        if reasons:
            rows.append((g,tid,' + '.join(reasons)))
    return rows,unknown

def scan(mode,emit):
    emit('status','Ищу вкладку мониторинга…')
    hwnd,doc=locate()
    page=Page(hwnd,doc)
    emit('status','Проверяю выбранный статус «Открыт» и фильтр «Диспенсер»…')
    page.auto_expand=mode=='scan'
    page.panel('Перед началом проверки',initial=True)
    named(page.d.find(50000),'Поиск').pattern('Invoke')
    options=page.d.find(50007)
    for g in GROUPS:named(options,g).pattern('SelectionItem')
    if mode=='check':
        emit('ready','Видны 23 группы и фильтры. Чтение выдачи проверяется во время поиска.')
        return
    try:
        previous=snapshot(page.d,False)
    except RuntimeError:
        previous=({},page.d)
    seen=set()
    for g in GROUPS:
        emit('status',g+'   /   BYN (текущее)')
        issue=''
        try:
            current=search(page,g,False,previous)
        except NoResultShape:
            previous=({},page.d)
            emit('group',dict(g=g,opened={},down=[],issue='Нет выдачи BYN'))
            continue
        if seen.intersection(current[0]):
            emit('status',g+'   /   Повтор TID — перепроверяю выдачу')
            time.sleep(1.2)
            try:
                page.d=fresh_doc(page.hwnd)
                check1=page.read_result(g,False)
                time.sleep(.8)
                check2=page.read_result(g,False)
                if check1[0]!=check2[0]:raise RuntimeError('Нестабильная таблица')
                current=check2
            except RuntimeError:
                emit('group',dict(g=g,opened={},down=[],issue='Повтор TID, сверить группу'))
                previous=current
                continue
        opened=current[0]
        down=[]
        previous=current
        if opened:
            emit('status',g+'   /   Диспенсер — только TID')
            try:
                previous=search(page,g,True,current)
                down=list(previous[0])
            except NoResultShape:
                issue='Диспенсер не проверен'
                previous=({},page.d)
        if not set(down).issubset(opened):
            issue='Диспенсер не подтверждён'
            down=[]
        analyse(g,opened,down,set())
        seen.update(opened)
        emit('group',dict(g=g,opened=opened,down=down,issue=issue))
    emit('done','Готово. В списке только Dispenser Down и нулевой остаток BYN. Верните нужные фильтры в Firefox.')

def worker(mode,channel):
    global ole,api
    stage='Загрузка интерфейса доступности Windows'
    def emit(kind,data):
        nonlocal stage
        if kind=='status':stage=data
        channel.send((kind,data))
    try:
        emit('status',stage)
        if C.sizeof(P)!=8:raise RuntimeError('Требуется 64-разрядный Python.')
        ole=C.WinDLL('ole32')
        check(ole.CoInitializeEx(None,0))
        try:
            start_api()
            scan(mode,emit)
        finally:
            api=None
            ole.CoUninitialize()
    except Exception as exc:
        emit('error',stage+'\n'+str(exc))
    finally:
        channel.close()

def reconcile(history):
    owners={}
    for g,opened,down,issue in history:
        for tid in opened:owners.setdefault(tid,[]).append(g)
    repeats={tid:groups for tid,groups in owners.items() if len(groups)>1}
    for g,opened,down,issue in history:
        valid={k:v for k,v in opened.items() if k not in repeats}
        hits,count=analyse(g,valid,[t for t in down if t in valid],set())
        conflicts=sorted(repeats.keys() & opened.keys())
        if conflicts:issue=(issue+'  ' if issue else '')+'Повтор TID × '+str(len(conflicts))
        yield g,hits,count,issue,[(g,t,'Также в '+', '.join(x for x in repeats[t] if x!=g)) for t in conflicts]


# Engineer_RedEye · visual components from the user's Monitoring Launcher
import math
from tkinter import Button, Canvas, Frame, PhotoImage, LEFT, RIGHT
COLORS = {
    "background": "#070707", "panel": "#0e0e0e", "card": "#121212",
    "card_alt": "#252525", "input": "#080808", "border": "#343434",
    "text": "#f6f6f6", "muted": "#b5b5b5", "subtle": "#969696",
    "accent": "#ff4150", "green": "#f2f2f2", "amber": "#ff9a9f",
    "red": "#ff5360", "white": "#ffffff",
}
BG, PANEL, CARD = COLORS["background"], COLORS["panel"], COLORS["card"]
INK, MUTED, SIGNAL = COLORS["text"], COLORS["muted"], COLORS["accent"]


def mono(size, bold=False):
    return ("Consolas" if os.name == "nt" else "DejaVu Sans Mono", -size, "bold" if bold else "normal")


def font(size, bold=False):
    if size <= 15:
        return mono(size, bold)
    return ("Segoe UI" if os.name == "nt" else "Inter", -size, "bold" if bold else "normal")


def mix(a, b, t):
    return "#" + "".join(f"{round(int(a[i:i+2], 16)*(1-t) + int(b[i:i+2], 16)*t):02x}"
                          for i in (1, 3, 5))


def rounded(canvas, x, y, w, h, radius, fill, edge="", **options):
    r = min(3, radius, w / 2, h / 2)
    return canvas.create_polygon(x+r, y, x+w-r, y, x+w, y, x+w, y+r, x+w, y+h-r, x+w, y+h,
                                 x+w-r, y+h, x+r, y+h, x, y+h, x, y+h-r, x, y+r, x, y,
                                 smooth=True, splinesteps=20, fill=fill, outline=edge, **options)


def icon(c, key, x, y, color, scale=1):
    def line(*coords):
        pts = [p * scale + (x if i % 2 == 0 else y) for i, p in enumerate(coords)]
        c.create_line(*pts, fill=color, width=2*scale, capstyle="round", joinstyle="round")

    if key == "Charts":
        line(-10, 1, -6, 1, -3, -8, 2, 8, 5, -2, 7, 1, 10, 1)
    elif key == "NSD":
        line(-8, -6, 0, -9, 8, -6, 8, 0, 6, 5, 0, 10, -6, 5, -8, 0, -8, -6)
        line(-3, 0, -1, 2, 3, -2)
    elif key == "SVBO":
        line(-9, -4, 8, -4, 4, -8)
        line(9, 4, -8, 4, -4, 8)
    elif key == "links":
        for row, offset in ((-5, 4), (5, -4)):
            line(-9, row, 9, row)
            c.create_oval(x+offset-3, y+row-3, x+offset+3, y+row+3,
                          fill=c["bg"], outline=color, width=2)
    elif key == "open":
        line(-6, 6, 6, -6)
        line(-4, -6, 6, -6, 6, 4)
    elif key == "next":
        line(-8, 0, 8, 0, 2, -6)
        line(8, 0, 2, 6)


def brand_icon(master, size):
    """Pixel eye with stepped white lids, a dark iris and a crimson pupil."""
    image = PhotoImage(master=master, width=size, height=size)
    pixels = []
    for y in range(size):
        row = []
        for x in range(size):
            u, v = int(x*22/size)-10.5, int(y*22/size)-10.5
            d = math.hypot(u, v)
            gap = 5.7*(1-(abs(u)/10.5)**1.7) - abs(v)
            color = PANEL
            if gap >= -.6:
                color = "#fafafa" if gap < 1.2 else "#b5b5b5" if int(v+.5)%2 else "#eeeeee"
                if d < 4.95:
                    color = "#080808"
                if d < 2.65:
                    color = "#ff2335"
                if (u, v) == (-.5, -1.5):
                    color = "#ffffff"
            if abs(u) in (7.5, 8.5, 9.5) and abs(v)==7.5 or abs(u)==9.5 and abs(v) in (5.5,6.5):
                color = SIGNAL
            row.append(color)
        pixels.append("{"+" ".join(row)+"}")
    image.put(" ".join(pixels))
    return image


class Action(Frame):
    """Rounded border around a real Tk button so Tab and Space still work."""
    def __init__(self, parent, text, command, secondary=False, compact=False,
                 accent=None, glyph=None):
        base = parent["bg"]
        super().__init__(parent, bg=base)
        self.normal = "#1c1c1c" if accent else (COLORS["card_alt"] if secondary else "#d82030")
        self.ink = accent or "#ffffff"
        self.hover = "#3b1d20" if accent else ("#373737" if secondary else "#f52d3d")
        self.edge = "#414141" if secondary else ""
        self.job = None
        self.tone = self.normal
        self.surface = Canvas(self, bg=base, bd=0, highlightthickness=0)
        self.surface.place(relwidth=1, relheight=1)
        center = self.center = Frame(self, bg=self.normal, cursor="hand2")
        center.pack(expand=True, padx=13, pady=4 if compact else 7)
        self.glyph = None
        if glyph:
            self.glyph = Canvas(center, width=22, height=22, bd=0,
                                highlightthickness=0, bg=self.normal, cursor="hand2")
            self.glyph.pack(side=LEFT if glyph == "links" else RIGHT,
                            padx=(0, 7) if glyph=="links" else (8, 0))
            icon(self.glyph, glyph, 11, 11, SIGNAL if accent else self.ink, .9)
        self.pressed = False
        self.button = Button(center, text=text, command=command, font=mono(12 if compact else 13, True),
                             bg=self.normal, fg=self.ink, activebackground=self.hover,
                             activeforeground=self.ink, disabledforeground=MUTED, relief="flat",
                             default="disabled", takefocus=True, bd=0, padx=0, pady=3,
                             highlightthickness=0, cursor="hand2")
        self.button.pack(side=LEFT)
        self.button.bind("<Return>", lambda e: self.invoke())
        self.button.bind("<FocusIn>", self._draw)
        self.bind("<Destroy>", self._cleanup)
        self.button.bind("<FocusOut>", self._draw)
        self.bind("<Configure>", self._draw)
        for widget in (self, self.surface, center, self.glyph, self.button):
            if widget is None:
                continue
            widget.bind("<Enter>", lambda e: self._fade(self.hover))
            widget.bind("<Leave>", self._leave)
            if widget is not self.button:
                widget.bind("<ButtonPress-1>", self._press)
                widget.bind("<ButtonRelease-1>", self._release)

    def _cleanup(self, event):
        if self.job:
            self.after_cancel(self.job)
            self.job = None

    def invoke(self):
        return self.button.invoke()

    def _press(self, event):
        self.pressed = self.button["state"] != "disabled"

    def _release(self, event):
        pressed, self.pressed = self.pressed, False
        if pressed and self._inside(event):
            self.invoke()

    def _inside(self, e):
        return (0 <= e.x_root-self.winfo_rootx() < self.winfo_width()
                and 0 <= e.y_root-self.winfo_rooty() < self.winfo_height())

    def _leave(self, event):
        if not self._inside(event):
            self._fade(self.normal)

    def _draw(self, _event=None):
        self.surface.delete("all")
        focused = self.focus_get() == self.button
        rounded(self.surface, 1, 1, self.winfo_width()-2, self.winfo_height()-2, 10,
                self.tone, INK if focused else self.edge, width=2 if focused else 1)
        self.button.configure(bg=self.tone, activebackground=self.tone)
        self.center.configure(bg=self.tone)
        if self.glyph:
            self.glyph.configure(bg=self.tone)

    def _fade(self, target):
        if self.job:
            self.after_cancel(self.job)
            self.job = None
        if self.button["state"] == "disabled":
            target = COLORS["card_alt"]
        if target == self.tone:
            return
        start = self.tone
        started = time.monotonic()

        def frame():
            t = min(1, (time.monotonic()-started) / .13)
            self.tone = mix(start, target, 1 - (1-t)**3)
            self._draw()
            self.job = self.after(16, frame) if t < 1 else None

        frame()

    def configure(self, **kw):
        self.button.configure(**kw)
        if "state" in kw:
            self._fade(self.normal)
            self.button.configure(cursor="arrow" if kw["state"] == "disabled" else "hand2")


class TerminalEye(Canvas):
    """A decorative view. All mouse coordinates are local to this widget's animation."""
    def __init__(self, master):
        super().__init__(master, bg=BG, width=1, height=1, highlightthickness=0, bd=0)
        self.base = "#0b0b0b"
        self.job = None
        self.bind("<Configure>", self.resize)
        self.bind("<Unmap>", self.stop)
        self.bind("<Map>", self.resize)
        self.bind("<Destroy>", self.stop)

    def stop(self, _event=None):
        if self.job:
            self.after_cancel(self.job)
            self.job = None

    def resize(self, event):
        self.stop()
        if self.winfo_ismapped():
            self.job = self.after(32, self.paint)

    def paint(self):
        self.job = None
        w, h = self.winfo_width(), self.winfo_height()
        if not self.winfo_ismapped() or w < 580 or h < 120:
            return
        self.delete("all")
        self.create_rectangle(1, 1, w-2, h-2, fill=self.base, outline="#373737")
        left = max(456, int(.448*w))
        right = w-22
        cx, cy = (left+right)//2, h//2
        self.center = cx, cy
        # Short ruler marks, scan lines and a viewfinder.
        for y in range(14, h-12, 4):
            self.create_line(left, y, right, y, fill="#141414")
        for x in range(cx%18 + ((left+17-cx%18)//18)*18, right, 18):
            for y in range(cy%18+18, h-14, 18):
                self.create_line(x, y, x+2, y, fill="#303030", width=2)
        for i in (-1, 1):
            x = left if i == 1 else right
            for j in (-1, 1):
                y = 16 if j == 1 else h-17
                self.create_line(x+16*i, y, x, y, x, y+13*j, fill=SIGNAL, width=2)
            self.create_line(x+5*i, cy, x+28*i, cy, fill="#999999")
            for n in range(-3, 4):
                if n:
                    self.create_line(x+5*i, cy+n*10, x+10*i, cy+n*10, fill="#525252")
        for n in range(-5, 6):
            x = cx + n*9
            for y, d in ((13, 1), (h-14, -1)):
                self.create_line(x, y, x, y+d*(6 if not n else 3),
                                 fill=SIGNAL if not n else "#505050")
        width = min((right-left)*.39, h*1.01)
        height = min((h-52)*.412, width*.41)
        radius = min(height*.63, width*.31)
        self.travel = (min(width*.31, height*.92), height*.24)
        self.offset = (0., 0.)
        self._lids(cx, cy, width, height)
        self._iris(cx, cy, radius)
        self.last_frame = time.monotonic()
        self.follow()

    def _lids(self, cx, cy, width, height):
        # Text rows form the sclera. Vary the density by distance from the lids.
        from tkinter.font import Font
        face = self.ascii_font = Font(self, font=mono(max(8, min(13, int(height/7))), True))
        dx = max(1, face.measure("M"))
        dy = max(6, abs(face.cget("size"))-1)
        cols = int(width/dx)
        rows = int(height/dy) + 1
        for j in range(-rows, rows+1):
            chars = []
            for i in range(-cols, cols+1):
                x = abs(i*dx/width)
                gap = 1 - x**1.85 - abs(j*dy/height)
                pattern = "  "
                if gap >= 0:
                    pattern = (".:-" if gap < .08 else "+*=:/" if gap < .20 else
                               "%#*+=@" if gap < .4 else "@$#%8M#")
                chars.append(pattern[(i*17+j*13+i*j*7+i*i) % len(pattern)])
            self.create_text(cx, cy+j*dy, text="".join(chars), fill="#d6d6d6",
                             font=face, anchor="center")
        # The eyelids are built from short steps, like a low-resolution terminal glyph.
        for side in (-1, 1):
            for n in range(-40, 41):
                x = n/40
                curve = 1-abs(x)**1.85
                y = cy + side * round((height+3)*curve/3)*3
                u = round(cx + (n-.5)*width/40)
                v = round(cx + (n+.5)*width/40)
                weight = 6 if side == -1 else 4
                self.create_rectangle(u, y-weight//2, v, y+weight//2, fill=INK, outline="")
                if abs(x) < .94 and (n%4 or side==-1):
                    y += side*(6+round(5*curve))
                    self.create_line(u, y, v, y, fill="#888888", width=2)
                if .32 < abs(x) < .88 and n%2 == 0:
                    self.create_line(u, y+side*4, u+3, y+side*4, fill="#555555", width=2)

    def _iris(self, cx, cy, radius):
        def ring(r, fill, edge="", stroke=1):
            r *= radius
            self.create_oval(cx-r, cy-r, cx+r, cy+r, outline=edge, width=stroke,
                             fill=fill, tags="gaze")

        ring(1.04, "#050505", "#111111", 2)
        ring(.94, "#101010", "#efefef", 2)
        for n in range(84):
            angle = n * math.tau/84
            a, b = math.cos(angle)*radius, math.sin(angle)*radius
            r = .53 + (n*41%13)*.013
            color = ("#ffffff", "#6a6a6a", "#adadad", "#464646")[n%4]
            self.create_line(cx+r*a, cy+r*b, cx+.86*a, cy+.86*b, fill=color,
                             width=2 if n%3 == 0 else 1, tags="gaze")
        ring(.54, "#070707", "#969696")
        ring(.46, "#520508")
        ring(.405, "#ab0912")
        ring(.34, "#ff1a2c", "#ff4956")
        ring(.235, "#ff3440")
        for dx, dy, size in ((-.175,-.185,.085), (-.02,-.265,.04)):
            x, y, r = cx+dx*radius, cy+dy*radius, radius*size
            self.create_rectangle(x-r, y-r, x+r, y+r, fill="#ffffff", outline="", tags="gaze")

    def follow(self):
        self.job = None
        if not self.winfo_ismapped():
            return
        px, py = self.winfo_pointerxy()
        cx, cy = self.center
        dx, dy = px-self.winfo_rootx()-cx, py-self.winfo_rooty()-cy
        # Saturate gradually near the edges and preserve the direction of the gaze.
        rx, ry = self.travel
        norm = math.hypot(dx/rx, dy/ry, 2.8)
        tx, ty = dx/norm, dy/norm
        x, y = self.offset
        now = time.monotonic()
        dt = min(.035, now-self.last_frame)
        self.last_frame = now
        alpha = 1 - math.exp(-dt*18)
        moving = math.hypot(tx-x, ty-y) > .3
        if moving:
            u, v = (tx-x)*alpha, (ty-y)*alpha
            self.move("gaze", u, v)
            self.offset = (x+u, y+v)
        self.job = self.after(16 if moving else 48, self.follow)



def draw_metric(c,w,h,i,title,value):
    c.delete("all")
    if w<70 or h<35:return
    c.create_rectangle(0,0,w-1,h-1,outline=COLORS["border"],fill=CARD)
    x,y=34,h//2
    c.create_rectangle(x-19,y-19,x+19,y+19,fill="#191919",outline="#3c3c3c")
    c.create_line(x-19,y-11,x-19,y-19,x-11,y-19,fill=SIGNAL,width=2)
    c.create_line(x+11,y+19,x+19,y+19,x+19,y+11,fill=SIGNAL,width=2)
    if i==0:
        icon(c,"Charts",x,y,INK)
    elif i==1:
        c.create_oval(x-9,y-9,x+4,y+4,outline=INK,width=2)
        c.create_line(x+3,y+3,x+10,y+10,fill=INK,width=2)
    elif i==2:
        c.create_line(x-10,y+8,x,y-9,x+10,y+8,x-10,y+8,fill=INK,width=2,joinstyle='round')
        c.create_line(x,y-3,x,y+2,fill=INK,width=2)
        c.create_line(x,y+4,x,y+6,fill=INK,width=2)
    else:
        c.create_rectangle(x-11,y-7,x+11,y+7,outline=INK,width=2)
        c.create_oval(x-3,y-3,x+3,y+3,outline=INK,width=2)
    c.create_text(68,y-12,text=title,font=mono(13,True),fill=MUTED,anchor='w')
    c.create_text(67,y+10,text=str(value),font=mono(24,True),fill=SIGNAL if value and i>=2 else INK,anchor='w')

def main():
    root=tk.Tk()
    root.title('ATM Watch 5.1   /   Engineer_RedEye')
    sw,sh=root.winfo_screenwidth(),root.winfo_screenheight()
    root.geometry(f'{min(1180,sw-40)}x{min(850,sh-85)}')
    root.minsize(min(870,sw-40),min(595,sh-85))
    root.configure(bg=BG)
    def frame(master,color=BG,**kw):
        return Frame(master,bg=color,bd=0,**kw)
    def label(master,text,size=13,color=INK,bold=False,**kw):
        return tk.Label(master,text=text,bg=master["bg"],fg=color,font=mono(size,bold),
                        bd=0,padx=0,pady=0,**kw)
    header=frame(root,PANEL,height=62)
    header.pack(fill='x')
    header.pack_propagate(False)
    logo=brand_icon(root,42)
    root.iconphoto(True,logo)
    tk.Label(header,image=logo,bg=PANEL,bd=0).pack(side='left',padx=(22,9))
    label(header,'ATM Watch',18,INK,True).pack(side='left')
    frame(header,SIGNAL,width=7,height=15).pack(side='left',padx=(5,0))
    clock=label(header,'',14,MUTED)
    clock.pack(side='right',padx=22)
    def tick():
        clock.configure(text=time.strftime('%d.%m.%Y    %H:%M:%S'))
        root.after(1000,tick)
    tick()
    nav=frame(header,PANEL,width=408,height=62)
    nav.place(relx=.49,rely=.5,anchor='center')
    titles=['Результаты','Ход проверки','Повторы TID']
    nav_buttons=[]
    for i,title in enumerate(titles):
        btn=Button(nav,text=title,command=lambda index=i:select(index),font=mono(14,True),
                   bg=PANEL,fg=MUTED,activebackground=PANEL,activeforeground=SIGNAL,
                   cursor='hand2',relief='flat',bd=0,highlightthickness=1,
                   highlightcolor=SIGNAL,highlightbackground=PANEL)
        btn.place(x=i*136+2,y=6,width=132,height=49)
        btn.bind('<Return>',lambda e,b=btn:b.invoke())
        nav_buttons.append(btn)
    marker=frame(nav,SIGNAL,height=3,width=105)
    marker.place(x=15,y=59)
    frame(root,COLORS['border'],height=1).pack(fill='x')
    footer=frame(root,PANEL,height=42)
    footer.pack(side='bottom',fill='x')
    footer.pack_propagate(False)
    label(footer,'>_',16,SIGNAL,True).pack(side='left',padx=(22,9))
    label(footer,'ENGINEER_REDEYE  /  5.1',12,MUTED).pack(side='right',padx=22)
    note=tk.StringVar(value='Откройте мониторинг в Firefox, раскройте фильтры и оставьте статус «Открыт».')
    footer_text=label(footer,'',12,MUTED,textvariable=note,anchor='w',justify='left')
    footer_text.pack(side='left',fill='both',expand=True)
    footer_text.bind('<Configure>',lambda e:footer_text.configure(wraplength=max(100,e.width-10)))
    frame(root,COLORS['border'],height=1).pack(side='bottom',fill='x')

    body=frame(root)
    body.pack(fill='both',expand=True,padx=24,pady=(15,12))
    hero=TerminalEye(body)
    hero.configure(height=188)
    hero.pack(fill='x')
    info=frame(hero,hero.base)
    info.place(x=24,rely=.5,anchor='w')
    heading=frame(info,hero.base)
    heading.pack(anchor='w')
    label(heading,'>',32,SIGNAL,True).pack(side='left',padx=(0,8))
    label(heading,'Панель дежурного',30,INK,True).pack(side='left')
    summary=frame(info,hero.base)
    summary.pack(anchor='w',pady=(5,14))
    state=label(summary,'Готов к запуску',13,MUTED,True)
    state.pack(side='left')
    position=label(summary,'',13,MUTED)
    position.pack(side='left')
    bar=frame(info,hero.base)
    bar.pack(anchor='w')
    overview=frame(body)
    overview.pack(fill='x',pady=(12,8))
    label(overview,'//',17,SIGNAL,True).pack(side='left',padx=(0,7))
    label(overview,'СВОДКА',17,INK,True).pack(side='left')
    caution=label(overview,'',12,MUTED)
    caution.pack(side='right')
    strip=Canvas(overview,height=14,width=1,bg=BG,highlightthickness=0,bd=0)
    strip.pack(side='left',fill='x',expand=True,padx=(18,20))
    cards=frame(body)
    cards.pack(fill='x')
    tiles=[]
    for i,name in enumerate(('Открыто ATM','Найдено','Dispenser Down','BYN 0.00')):
        cards.columnconfigure(i,weight=1,uniform='tile')
        c=Canvas(cards,height=77,width=1,bg=CARD,bd=0,highlightthickness=0)
        c.grid(row=0,column=i,padx=(6 if i else 0,6 if i<3 else 0),sticky='ew')
        tiles.append((c,name))
    tools=frame(body)
    tools.pack(fill='x',pady=(13,9))
    label(tools,'//',17,SIGNAL,True).pack(side='left',padx=(0,7))
    report_name=label(tools,'РЕЗУЛЬТАТЫ',17,INK,True)
    report_name.pack(side='left')
    report_count=label(tools,'',13,MUTED)
    report_count.pack(side='left',padx=9)
    query=tk.StringVar()
    searchbox=frame(tools,COLORS['input'],highlightthickness=1,highlightbackground=COLORS['border'])
    searchbox.pack(side='right',padx=(8,0))
    glass=Canvas(searchbox,width=29,height=29,bg=COLORS['input'],bd=0,highlightthickness=0)
    glass.pack(side='left')
    glass.create_oval(7,7,17,17,outline=MUTED,width=2)
    glass.create_line(16,16,22,22,fill=MUTED,width=2)
    entry=tk.Entry(searchbox,textvariable=query,width=18,relief='flat',bg=COLORS['input'],
                   fg=INK,insertbackground=SIGNAL,font=mono(13),bd=0,highlightthickness=0)
    entry.pack(side='left',ipady=4)
    hint=label(searchbox,'Поиск  Ctrl+F',12,COLORS['subtle'])
    clear_btn=Button(searchbox,text='×',fg=MUTED,bg=COLORS['input'],font=mono(17),
                     bd=0,padx=6,pady=0,activeforeground=SIGNAL,activebackground=PANEL,
                     highlightthickness=0,relief='flat',cursor='hand2',command=lambda:query.set(''))
    clear_btn.pack(side='right')
    def search_focus(event=None):
        if query.get() or root.focus_get()==entry:hint.place_forget()
        else:hint.place(x=29,rely=.5,anchor='w')
        searchbox.configure(highlightbackground=SIGNAL if root.focus_get()==entry else COLORS['border'])
    for widget in (hint,glass):
        widget.bind('<Button-1>',lambda e:entry.focus_set())
    entry.bind('<FocusIn>',search_focus)
    entry.bind('<FocusOut>',search_focus)
    root.bind('<Control-f>',lambda e:entry.focus_set())
    entry.bind('<Escape>',lambda e:query.set(''))
    theme=ttk.Style(root)
    theme.theme_use('clam')
    theme.layout('Treeview',[('Treeview.treearea',{'sticky':'nswe'})])
    theme.configure('Treeview',background=CARD,fieldbackground=CARD,foreground=INK,
                    rowheight=34,font=mono(14),borderwidth=0,relief='flat')
    theme.configure('Treeview.Heading',background='#1d1d1d',foreground=MUTED,relief='flat',
                    borderwidth=0,font=mono(13,True),padding=(7,8))
    theme.map('Treeview',background=[('selected','#4c2225')],foreground=[('selected',INK)])
    theme.map('Treeview.Heading',background=[('active','#282828')])
    theme.configure('Vertical.TScrollbar',background='#383838',troughcolor=PANEL,
                    bordercolor=PANEL,arrowcolor=MUTED,lightcolor=PANEL,darkcolor=PANEL,arrowsize=12)
    tablebox=frame(body,CARD,highlightthickness=1,highlightbackground=COLORS['border'])
    tablebox.pack(fill='both',expand=True)
    holders=[];views=[];empty=[]
    for i in range(3):
        holder=frame(tablebox,CARD)
        holder.place(x=0,y=0,relwidth=1,relheight=1)
        holders.append(holder)
        cols=[HEAD,('Группа','Открыто','Совпадений','BYN прочитано / всего','Диспенсер'),
              ('Группа','Банкомат','Где ещё найден')][i]
        tree=ttk.Treeview(holder,columns=cols,show='headings',selectmode='browse')
        for col,width in zip(cols,(168,176,410) if i!=1 else (125,90,110,187,238)):
            tree.heading(col,text=col,anchor='w')
            tree.column(col,width=width,anchor='w')
        scroll=ttk.Scrollbar(holder,command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        tree.pack(fill='both',expand=True)
        for tag,color,txt in [('warn','#301517','#ffadb4'),('odd','#171717',INK),('even',CARD,INK)]:
            tree.tag_configure(tag,background=color,foreground=txt)
        views.append(tree)
        empty.append(label(holder,'',14,MUTED))
    bottom=frame(body)
    bottom.pack(side='bottom',fill='x',pady=(10,0))
    # Allocate the toolbar first, leaving all remaining height to the table.
    tablebox.pack_forget()
    tablebox.pack(fill='both',expand=True)
    records=[[],[],[]];flags=[]
    current=0;marker_x=15.;target_x=15.
    shown=[0.0]*5;goal=[0]*5
    def select(idx):
        nonlocal current,target_x
        current=idx
        target_x=15+136*idx
        holders[idx].tkraise()
        for i,b in enumerate(nav_buttons):b.configure(fg=SIGNAL if i==idx else MUTED)
        report_name.configure(text=titles[idx].upper())
        report_count.configure(text=str(len(views[idx].get_children())))
        copy_btn.configure(state='disabled' if idx==1 else 'normal')
        feedback.configure(text='Подробности по каждой группе' if idx==1 else 'Двойной щелчок копирует TID',fg=MUTED)
    root.bind('<Control-Tab>',lambda e:(select((current+1)%3),'break')[1])
    def filter_rows(*_):
        search_focus()
        key=query.get().casefold().strip()
        for i,tree in enumerate(views):
            old=tree.selection()
            saved=tree.item(old[0],'values')[:2] if old else ()
            top=tree.yview()
            tree.delete(*tree.get_children())
            rows=[(row,tag) for row,tag in records[i] if key in ' '.join(map(str,row)).casefold()]
            for j,(row,tag) in enumerate(rows):
                item=tree.insert('','end',values=row,tags=(tag or ('odd' if j%2 else 'even'),))
                if saved and tuple(map(str,row[:2]))==tuple(saved):tree.selection_set(item)
            if top and not _:tree.yview_moveto(top[0])
            if rows:empty[i].place_forget()
            else:
                title='Нет совпадений по запросу' if key else [
                    'Запустите проверку или откройте учебный пример' if not completed else 'Совпадений пока нет',
                    'Здесь появятся данные по группам','Повторов TID нет'][i]
                empty[i].configure(text=title)
                empty[i].place(relx=.5,rely=.60,anchor='center')
        report_count.configure(text=str(len(views[current].get_children())))
    query.trace_add('write',filter_rows)
    prev=None
    def animate():
        nonlocal marker_x,prev
        if not root.winfo_ismapped():
            root.after(180,animate)
            return
        if abs(target_x-marker_x)>.01:
            marker_x+=.28*(target_x-marker_x)
            marker.place_configure(x=round(marker_x))
        moving=False
        for i,n in enumerate(goal):
            if n!=shown[i]:
                moving=True
                shown[i]=n if abs(n-shown[i])<.02 else shown[i]+(n-shown[i])*.2
        key=(busy,test,completed,skipped,stopflag,note.get(),tuple(flags),strip.winfo_width(),
             tuple((c.winfo_width(),c.winfo_height()) for c,_ in tiles))
        if key!=prev or moving:
            text,color=('Проверка…',SIGNAL) if busy else ('Учебные данные',SIGNAL) if test else ('Остановлено',SIGNAL) if stopflag or note.get().startswith('Остановлено') else ('Есть пропуски',SIGNAL) if skipped else ('Завершено',INK) if completed==len(GROUPS) else ('Готов к запуску',MUTED)
            state.configure(text=text,fg=color)
            for i,(tile,name) in enumerate(tiles):
                draw_metric(tile,tile.winfo_width(),tile.winfo_height(),i,name,round(shown[i]))
        if key!=prev or moving or busy:
            strip.delete('all')
            step=strip.winfo_width()/len(GROUPS)
            for j in range(len(GROUPS)):
                x=int(j*step);width=max(1,int(step)-3)
                strip.create_rectangle(x,4,x+width,10,fill='#2c2c2c',outline='')
                fraction=max(0,min(1,shown[4]-j))
                if fraction:
                    fill=SIGNAL if j<len(flags) and flags[j] else '#dedede'
                    strip.create_rectangle(x,4,x+round(width*fraction),10,fill=fill,outline='')
                elif busy and j==completed:
                    strip.create_rectangle(x,4,x+width,10,outline='',fill=mix('#552028',SIGNAL,.5+.5*math.sin(time.monotonic()*5)))
        prev=key
        root.after(18 if moving or abs(target_x-marker_x)>.01 else 70 if busy else 95,animate)
    def resize(e):
        if e.widget!=root:return
        compact=e.height<730
        hero.configure(height=max(132,min(212,int(e.height*.235))))
        for tile,_ in tiles:tile.configure(height=60 if compact else 77)
        theme.configure('Treeview',rowheight=29 if compact else 34)
    root.bind('<Configure>',resize)
    muted=MUTED
    seen=set()
    proc=None
    busy=False
    stopflag=False
    history=[]
    completed=0
    unknown=0
    skipped=0
    test=False
    def refresh():
        flags[:]=[tag=="warn" for _,tag in records[1]]
        reasons=[r[0][2] for r in records[0]]
        goal[:]=[sum(len(h[1]) for h in history),len(reasons),sum('Dispenser Down' in r for r in reasons),sum('BYN 0.00' in r for r in reasons),completed]
        position.configure(text=f'   ·   Группы  {completed} / {len(GROUPS)}')
        caution.configure(text=f'Неполных групп   {skipped}      •      BYN не прочитан   {unknown}',fg=SIGNAL if skipped else MUTED)
        filter_rows()
    def clear():
        nonlocal completed,unknown,skipped
        history.clear()
        for r in records:r.clear()
        query.set("")
        completed=unknown=skipped=0
        seen.clear()
        for v in views:
            v.delete(*v.get_children())
        select(0)
        refresh()
    def add(g,opened,down,issue=''):
        nonlocal completed,unknown,skipped
        if not test and (completed>=len(GROUPS) or g!=GROUPS[completed]):
            raise ValueError('Нарушен порядок проверки групп.')
        history.append((g,opened,down,issue))
        unknown=skipped=0
        for r in records:r.clear()
        for (group,hits,count,problem,conflicts),(_,raw,ds,original) in zip(reconcile(history),history):
            count=sum(not money(v) for v in raw.values())
            unknown+=count
            for row in hits:records[0].append((row,''))
            for row in conflicts:records[2].append((row,''))
            if count and not problem:
                problem=f'{len(ds)} • '+('BYN пусто' if all(not v for v in raw.values() if not money(v)) else 'формат BYN')
            warn=bool(problem or count)
            skipped+=int(warn)
            absent=original in ('Нет выдачи BYN','Повтор TID, сверить группу')
            values=(group,'—' if absent else len(raw),'—' if absent else len(hits),'—' if absent else f"{sum(bool(money(v)) for v in raw.values())}/{len(raw)}",problem or str(len(ds)))
            records[1].append((values,'warn' if warn else ''))
        completed+=1
        refresh()
    def reset_allowed():
        return not completed or test or messagebox.askyesno('Новый отчёт','Заменить текущий отчёт? Сохраните нужные результаты заранее.')
    def example():
        nonlocal test
        if not reset_allowed():return
        test=True
        clear()
        add('BR100 GRG',{'ATM15697':'500.00','ATM15842':'0.00'},['ATM15697'])
        add('BR200 NCR',{'ATM16732':'700.00'},['ATM16732'])
        add('BR300 WIN',{'ATM10238':'0.00','ATM10358':'10.00','ATM10374':'95.00'},['ATM10238'])
        add('BR400 NCR',{'ATM10561':'120.00','ATM15115':'220.00'},[])
        add('BR500 GRG',{'ATM17713':'0.00','ATM17328':'80.00'},[])
        note.set('Это вымышленные данные. Для работы нажмите «Проверить 23 группы».')
    channel=None
    def failure(data):
        note.set('Остановлено. '+data.splitlines()[-1][:165])
        messagebox.showerror('ATM Watch • Проверка не завершена',data)
    def start(mode):
        nonlocal busy,proc,stopflag,test,channel
        if busy:return
        if sys.platform!='win32':
            return messagebox.showinfo('Платформа','Доступ к Firefox требует Windows.')
        if mode=='scan' and not reset_allowed():return
        channel,sender=mp.Pipe(duplex=False)
        proc=mp.Process(target=worker,args=(mode,sender),daemon=True)
        try:proc.start()
        except Exception as exc:
            channel.close()
            sender.close()
            return failure(str(exc))
        sender.close()
        if mode=='scan' or test:
            test=False
            clear()
        busy=True
        stopflag=False
        for btn in buttons:btn.configure(state='disabled')
        scan_btn.pack_forget()
        stop.pack(side=LEFT,before=check_btn,padx=(0,8))
        stop.configure(state='normal')
        note.set('Запускаю локальную проверку Windows…')
        root.after(100,poll,False)
    def cancel():
        nonlocal stopflag
        stopflag=True
        if proc and proc.is_alive():proc.terminate()
        note.set('Проверка остановлена. В отчёте только завершённые группы.')
    def poll(finished):
        nonlocal busy,proc
        alive=proc.is_alive()
        try:
            while channel.poll():
                kind,data=channel.recv()
                if stopflag:continue
                if kind=='group':
                    try:add(**data)
                    except (TypeError,ValueError) as exc:
                        cancel()
                        failure(str(exc))
                elif kind=='error':
                    finished=True
                    failure(str(data))
                elif kind in ('done','ready','status'):
                    finished=kind!='status'
                    note.set(data if kind!='done' or not skipped else f'Неполная проверка. Откройте «Ход проверки». Красным отмечено групп — {skipped}.')
        except (EOFError,OSError):pass
        if alive:
            root.after(140,poll,finished)
            return
        busy=False
        stop.configure(state='disabled')
        stop.pack_forget()
        scan_btn.pack(side=LEFT,before=check_btn,padx=(0,8))
        for btn in buttons:btn.configure(state='normal')
        code=proc.exitcode
        proc.close()
        proc=None
        channel.close()
        if not finished and not stopflag:
            failure('Проверка Windows прервалась. Код '+str(code)+'\n'+note.get())

    def copy():
        idx=current
        if idx==1:return
        tree=views[idx]
        if tree.selection():
            root.clipboard_clear()
            tid=tree.item(tree.selection()[0],'values')[1]
            root.clipboard_append(tid)
            feedback.configure(text=tid+' скопирован',fg=INK)
            root.after(2200,lambda:feedback.configure(text='Двойной щелчок копирует TID',fg=muted))
    def save():
        if test or not completed:
            return messagebox.showinfo('Сохранение','Пока нет рабочих результатов.')
        tree=views[current]
        if query.get().strip() and not messagebox.askyesno('Фильтр включён','Сохранить только видимые строки?'):return
        path=filedialog.asksaveasfilename(defaultextension='.csv',initialfile=f'ATM_{completed-skipped}_of_{len(GROUPS)}_{current}.csv')
        if not path:return
        try:
            with open(path,'w',encoding='utf-8-sig',newline='') as f:
                writer=csv.writer(f,delimiter=';')
                writer.writerow(tree['columns'])
                writer.writerows(tree.item(i,'values') for i in tree.get_children())
        except OSError as exc:messagebox.showerror('CSV',str(exc))
    def close():
        if busy:
            cancel()
            root.after(150,close)
        else:root.destroy()

    scan_btn=Action(bar,'Проверить 23 группы',lambda:start('scan'),glyph='next')
    scan_btn.pack(side=LEFT,padx=(0,8))
    check_btn=Action(bar,'Проверить доступ',lambda:start('check'),secondary=True)
    check_btn.pack(side=LEFT)
    stop=Action(bar,'Остановить проверку',cancel)
    stop.configure(state='disabled')
    demo=Action(bottom,'Учебный пример',example,secondary=True,compact=True)
    demo.pack(side=LEFT)
    buttons=[check_btn,scan_btn,demo]
    copy_btn=Action(bottom,'Копировать TID',copy,secondary=True,compact=True,accent=INK)
    copy_btn.pack(side=RIGHT)
    Action(tools,'Экспорт CSV',save,secondary=True,compact=True,accent=INK,glyph='open').pack(side=RIGHT)
    feedback=label(bottom,'Двойной щелчок копирует TID',12,MUTED)
    feedback.pack(pady=8)
    for idx in (0,2):
        views[idx].bind('<Double-1>',lambda e:copy() if e.widget.identify_row(e.y) else None)
        views[idx].bind('<Control-c>',lambda e:copy())
    root.protocol('WM_DELETE_WINDOW',close)
    select(0)
    refresh()
    animate()
    root.mainloop()

if __name__=='__main__':
    mp.freeze_support()
    main()
