"""Presentation and local settings. No mutation of phone state."""
import asyncio
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile
import threading

CONFIRMATIONS={
 'INSTALL':('Привязать пакеты','Подтвердите установку выбранных пакетов и одну перезагрузку iPhone.'),
 'RESTORE':('Восстановить','Подтвердите восстановление выбранных исходных пакетов и одну перезагрузку iPhone.'),
 'RESET':('Сбросить привязки','Подтвердите штатное удаление выбранных привязок и одну перезагрузку iPhone.'),
 'FOREIGN':('Подтвердить иностранную SIM','Выбрана SIM другой страны. Подтвердите осознанно; далее будет отдельное подтверждение операции.'),
 'RETRY':('Повторить отправку','Подтвердите повторную отправку только согласно предупреждениям ядра.'),
 'YES':('Использовать старую запись','Подтвердите использование старой записи восстановления.'),
 'DELETE_CACHE':('Удалить комплект','Удалить только выбранный комплект скачанных пакетов? iPhone, данные восстановления и другие сборки не изменяются.'),
 'CLEAR':('Очистить кеш','Удалить только скачанные полные пакеты. Данные восстановления сохраняются.'),
 'DOWNLOAD':('Скачать пакеты','Подтвердите загрузку и проверку пакетов.'),
}
def confirmation_text(prompt):
    found=[v for k,v in CONFIRMATIONS.items() if re.search(r'(?<![A-Z])'+k+r'(?![A-Z])',prompt)]
    if len(found)==1:return found[0]
    # The adapter rejects unknown prompts before presenting them. Never hide an unknown request.
    return 'Подтвердить',prompt

def read_usb_ids():
    from pymobiledevice3.usbmux import list_devices
    async def probe():
        devices=await asyncio.wait_for(list_devices(),5)
        return tuple(sorted(str(d.serial) for d in devices if d.connection_type=='USB'))
    return asyncio.run(probe())

def system_theme():
    """Resolve OS appearance without changing any system setting.

    Return light when the desktop has no supported preference (e.g. Xvfb).
    All external probes are short, read-only and optional.
    """
    def probe(command):
        try:
            completed = subprocess.run(command, capture_output=True, text=True,
                                       timeout=0.35, check=False)
            return completed.stdout.strip().casefold() if completed.returncode == 0 else ''
        except (OSError, subprocess.SubprocessError):
            return ''
    if sys.platform == 'darwin':
        return 'dark' if probe(['/usr/bin/defaults', 'read', '-g', 'AppleInterfaceStyle']) == 'dark' else 'light'
    if sys.platform == 'win32':
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
                value, _ = winreg.QueryValueEx(key, 'AppsUseLightTheme')
            return 'dark' if value == 0 else 'light'
        except (OSError, ImportError):
            return 'light'
    # The portal is desktop-independent where available (GNOME, KDE, etc.).
    if os.environ.get('DBUS_SESSION_BUS_ADDRESS'):
        value = probe(['gdbus', 'call', '--session', '--dest', 'org.freedesktop.portal.Desktop',
                       '--object-path', '/org/freedesktop/portal/desktop', '--method',
                       'org.freedesktop.portal.Settings.Read', 'org.freedesktop.appearance', 'color-scheme'])
        if 'uint32 1' in value: return 'dark'
        if 'uint32 2' in value: return 'light'
    gtk = os.environ.get('GTK_THEME', '').casefold()
    if gtk:
        return 'dark' if 'dark' in gtk else 'light'
    desktop = os.environ.get('XDG_CURRENT_DESKTOP', '').casefold()
    if 'kde' in desktop:
        try:
            import configparser
            config = configparser.ConfigParser(interpolation=None)
            config.read(Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'kdeglobals', encoding='utf-8')
            color = config.get('Colors:Window', 'BackgroundNormal', fallback='')
            rgb = tuple(int(v) for v in color.split(','))
            if len(rgb) == 3 and all(0 <= v <= 255 for v in rgb):
                return 'dark' if sum(a*b for a,b in zip(rgb, (0.2126,0.7152,0.0722))) < 128 else 'light'
        except (OSError, ValueError, configparser.Error):
            pass
    if desktop or os.environ.get('DBUS_SESSION_BUS_ADDRESS'):
        value = probe(['gsettings', 'get', 'org.gnome.desktop.interface', 'color-scheme'])
        if 'prefer-dark' in value: return 'dark'
        if 'prefer-light' in value: return 'light'
        if 'dark' in probe(['gsettings', 'get', 'org.gnome.desktop.interface', 'gtk-theme']):
            return 'dark'
    return 'light'

def safe_photo_image(image, master):
    """PhotoImage whose Tcl command is never deleted from a worker thread.

    tkinter is not thread-safe: a garbage collection triggered inside a worker
    thread can run ImageTk.PhotoImage.__del__, which calls into Tcl while the
    main thread owns the interpreter. In the virtual-bench full run that
    deadlocked a reset worker inside plistlib while it held the device lock.
    A worker-side destructor therefore skips the Tcl call; the image belongs
    to a window/interpreter that is gone or will be torn down as a whole.
    """
    from PIL import ImageTk
    class _SafePhoto(ImageTk.PhotoImage):
        def __del__(self):
            if threading.current_thread() is not threading.main_thread():
                # Pillow keeps an inner tkinter.PhotoImage whose own
                # destructor also calls Tcl. Clearing its name makes that
                # destructor a no-op; the Tcl image belongs to a destroyed
                # interpreter and is released with it.
                inner = getattr(self, "_PhotoImage__photo", None)
                if inner is not None:
                    try:
                        inner.name = None
                    except Exception:
                        pass
                return
            try:
                ImageTk.PhotoImage.__del__(self)
            except Exception:
                pass
    return _SafePhoto(image, master=master)
def prefs_path(legacy):
    return Path.home()/'Library'/'Preferences'/'com.carrierselector.app.plist' if sys.platform=='darwin' else legacy


SETTINGS_SCHEMA = 2  # 7.0.0: the first launch adopts the system theme


def migrate_settings(data):
    """One-time settings migration for the final 7.0.0 release.

    A light/dark theme saved by a pre-7.0 build (RC4/RC5) must not override the
    system theme on the first 7.0.0 launch. The schema marker makes this
    one-time: save_settings writes it together with any later manual choice, so
    that choice is honoured on subsequent launches. A stored font size is
    dropped because the interface always uses 11 pt now. Every other stored
    value is preserved untouched.
    """
    if not isinstance(data, dict):
        data = {}
    migrated = dict(data)
    changed = 'font' in migrated
    migrated.pop('font', None)
    if data.get('settings_schema') == SETTINGS_SCHEMA:
        return (migrated, True) if changed else (data, False)
    migrated['settings_schema'] = SETTINGS_SCHEMA
    migrated['theme'] = 'system'
    return migrated, True

def plist_safe_settings(data):
    """Keep only the values plistlib can store.

    A legacy JSON settings file may contain null or other values a plist
    cannot encode. Such an entry cannot be preserved in the macOS preference
    file at all; it is dropped so the theme/font migration can still complete.
    """
    import datetime

    def clean(value):
        if value is None:
            return False, None
        if isinstance(value, bool):
            return True, value
        if isinstance(value, int):
            # plistlib stores 64-bit integers only.
            return (-(2 ** 63) <= value <= 2 ** 63 - 1), (
                value if -(2 ** 63) <= value <= 2 ** 63 - 1 else None)
        if isinstance(value, (str, float, bytes, datetime.datetime)):
            return True, value
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                ok, cleaned = clean(item)
                if ok:
                    result[str(key)] = cleaned
            return True, result
        if isinstance(value, (list, tuple)):
            result = []
            for item in value:
                ok, cleaned = clean(item)
                if ok:
                    result.append(cleaned)
            return True, result
        return False, None

    out = {}
    for key, value in data.items():
        ok, cleaned = clean(value)
        if ok:
            out[str(key)] = cleaned
    return out


def read_settings(legacy):
    target=prefs_path(legacy)
    if target!=legacy and target.exists():
        return plistlib.loads(target.read_bytes())
    return json.loads(legacy.read_text(encoding='utf-8'))

def write_settings(legacy,data):
    target=prefs_path(legacy)
    if target==legacy:
        from carrier_cdn.util import atomic_write_json
        atomic_write_json(target,data);return
    target.parent.mkdir(parents=True,exist_ok=True)
    if target.is_symlink():raise OSError('Настройки являются символической ссылкой')
    fd, name=tempfile.mkstemp(prefix='.carrierselector-',dir=target.parent)
    try:
        with os.fdopen(fd,'wb') as f:plistlib.dump(data,f);f.flush();os.fsync(f.fileno())
        os.replace(name,target)
    finally:Path(name).unlink(missing_ok=True)

def open_folder(path):
    path=Path(path);path.mkdir(parents=True,exist_ok=True)
    if sys.platform=='darwin':subprocess.Popen(['open',str(path)])
    elif os.name=='nt':os.startfile(str(path))
    else:subprocess.Popen(['xdg-open',str(path)])

def front_image_path(root,product):
    from device_art import MODELS
    if product not in MODELS:return None
    path=Path(root)/'assets'/'device-fronts'/(product.replace(',','_')+'.png')
    return path if path.is_file() else None

def panel_corners(root, p, radius=12, fill=None, outer=None):
    """Small opaque corner tiles for native panels; cheap to redraw in Tk 9."""
    cache = getattr(root, '_cs_panel_corners', None)
    if cache is None:
        cache = {}; root._cs_panel_corners = cache
    fill = fill or p['panel']; outer = outer or p['bg']
    key = (outer, fill, radius)
    if key in cache:
        return cache[key]
    from PIL import Image, ImageDraw, ImageTk, ImageOps
    size = radius * 2 + 2; scale = 3
    im = Image.new('RGB', (size * scale, size * scale), outer)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, size * scale - 1, size * scale - 1),
                        radius=radius * scale, fill=fill)
    quad = size * scale // 2
    tl = im.crop((0, 0, quad, quad)); tr = ImageOps.mirror(tl)
    bl = ImageOps.flip(tl); br = ImageOps.flip(tr)
    tiles = [safe_photo_image(x.resize((radius + 1, radius + 1), Image.Resampling.LANCZOS), master=root)
             for x in (tl, tr, bl, br)]
    cache[key] = tiles
    return tiles


def apply_rounding(root,style,p):
    """Nine-slice ttk images; retain native widget events, focus, arrows, state."""
    from PIL import Image,ImageDraw,ImageTk
    # Cache layouts per palette; retain PhotoImage references for window lifetime.
    cache=getattr(root,'_cs_rounding',None)
    if cache is None:
        cache={};root._cs_rounding=cache
        root._cs_base_layouts={n:style.layout(n) for n in ('TButton','TFrame','TEntry','TCombobox','TSpinbox','TCheckbutton')}
    key=p['bg'];suffix='dark' if key.startswith('#0e') else 'light'
    if key not in cache:
        photos=[];layouts={}
        def photo(fill,r,outline=None,outer=None):
            size=r*2+8;scale=3
            im=Image.new('RGBA',(size*scale,size*scale),outer or (0,0,0,0));d=ImageDraw.Draw(im)
            d.rounded_rectangle((0,0,size*scale-1,size*scale-1),radius=r*scale,fill=fill,outline=outline,width=scale if outline else 1)
            result=safe_photo_image(im.resize((size,size),Image.Resampling.LANCZOS),master=root);photos.append(result);return result
        def swap(layout,part,new):
            return [(new if n==part else n,dict(o,**({'children':swap(o['children'],part,new)} if 'children' in o else {}))) for n,o in layout]
        def elem(label,fill,r,part,styles,base,*,active=None,focus=None,disabled=None,outline=None,outer=None):
            name='CS.'+suffix+'.'+label
            normal=photo(fill,r,outline,outer);states=[]
            if disabled:states.append(('disabled',photo(disabled,r,outline,outer)))
            if active:states.append(('pressed',photo(active,r,outline,outer)));states.append(('active',photo(active,r,outline,outer)))
            if focus:states.append(('focus',photo(fill,r,focus,outer)))
            style.element_create(name,'image',normal,*states,border=r+1,padding=2,sticky='nsew')
            original=root._cs_base_layouts[base]
            layout=swap(original,part,name)
            if base=='TButton':
                # Explicit label layer: do not inherit platform-specific focus or
                # border layout flags from Tk 9. Native TButton bindings remain.
                layout=[(name,{'sticky':'nsew','children':[
                    ('Button.padding',{'sticky':'nsew','children':[
                        ('Button.label',{'sticky':'nsew'})]})]})]
            for st in styles:layouts[st]=layout
        elem('button',p['field'],8,'Button.border',['TButton','Nav.TButton'],'TButton',active=p['selection'],focus=p['blue'],disabled=p['field'],outer=p['panel'])
        elem('primary',p['blue'],8,'Button.border',['Primary.TButton','Active.Nav.TButton'],'TButton',active='#095d99',focus=p['fg'],disabled=p['field'],outer=p['panel'])
        elem('danger','#d9364b',8,'Button.border',['Danger.TButton'],'TButton',active='#b72b3d',focus=p['fg'],disabled=p['field'],outer=p['panel'])
        elem('panel',p['panel'],12,'Frame.border',['Panel.TFrame'],'TFrame',outer=p['bg'])
        # Scrollbars: a capsule thumb on a trough that matches the surface.
        # Clam draws a rectangular thumb and arrow buttons; both look sharp
        # inside rounded containers, so the layout is replaced.
        def capsule(vertical):
            w,h=(12,40) if vertical else (40,12); scale=4
            im=Image.new('RGB',(w*scale,h*scale),p['field'])
            ImageDraw.Draw(im).rounded_rectangle((0,0,w*scale-1,h*scale-1),radius=6*scale,fill=p['line'])
            return safe_photo_image(im.resize((w,h),Image.Resampling.LANCZOS),master=root)
        vthumb='CS.'+suffix+'.v.thumb'; hthumb='CS.'+suffix+'.h.thumb'
        vphoto=capsule(True); hphoto=capsule(False); photos.extend((vphoto,hphoto))
        style.element_create(vthumb,'image',vphoto,border=7,padding=0,sticky='ns')
        style.element_create(hthumb,'image',hphoto,border=7,padding=0,sticky='ew')
        layouts['Vertical.TScrollbar']=[('Vertical.Scrollbar.trough',{'sticky':'ns','children':[(vthumb,{'sticky':'ns','expand':'1'})]})]
        layouts['Horizontal.TScrollbar']=[('Horizontal.Scrollbar.trough',{'sticky':'ew','children':[(hthumb,{'sticky':'ew','expand':'1'})]})]
        # A custom indicator retains ttk Checkbutton state and keyboard bindings.
        def indicator(selected=False,disabled=False,focus=False):
            size=22; scale=4
            im=Image.new('RGBA',(size*scale,size*scale),(0,0,0,0));d=ImageDraw.Draw(im)
            border=p['muted'] if not disabled else p['line']
            if focus and not disabled:border=p['fg']
            fill=('#087bc1' if selected else p['field']) if not disabled else p['panel']
            d.rounded_rectangle((scale,scale,21*scale-1,21*scale-1),radius=5*scale,fill=fill,outline=border,width=2*scale)
            if selected:
                d.line([(6*scale,11*scale),(10*scale,15*scale),(16*scale,7*scale)],fill=p['muted'] if disabled else '#ffffff',width=2*scale,joint='curve')
            result=safe_photo_image(im.resize((size,size),Image.Resampling.LANCZOS),master=root);photos.append(result);return result
        check='CS.'+suffix+'.check.indicator'
        style.element_create(check,'image',indicator(),('disabled','selected',indicator(True,True)),('disabled',indicator(False,True)),('selected','focus',indicator(True,False,True)),('focus',indicator(False,False,True)),('selected',indicator(True)),sticky='')
        for st in ('TCheckbutton','Reset.TCheckbutton'):
            layouts[st]=[('Checkbutton.padding',{'sticky':'nsew','children':[(check,{'side':'left','sticky':''}),('Checkbutton.label',{'side':'left','sticky':'w'})]})]
        elem('fieldbutton',p['field'],8,'Button.border',['Field.TButton'],'TButton',active=p['selection'],focus=p['blue'],disabled=p['field'],outer=p['field'])
        elem('fieldprimary',p['blue'],8,'Button.border',['FieldPrimary.TButton'],'TButton',active='#095d99',focus=p['fg'],disabled=p['field'],outer=p['field'])
        elem('entry',p['field'],8,'Entry.field',['TEntry'],'TEntry',outline=p['line'],focus=p['blue'],outer=p['panel'])
        elem('combo',p['field'],8,'Combobox.field',['TCombobox'],'TCombobox',outline=p['line'],focus=p['blue'],outer=p['panel'])
        # Small antialiased glyph inside the rounded field, not a second button.
        def chevron(disabled=False):
            scale=4; w,h=28,16
            im=Image.new('RGBA',(w*scale,h*scale),(0,0,0,0));d=ImageDraw.Draw(im)
            d.line([(9*scale,5*scale),(14*scale,10*scale),(19*scale,5*scale)],fill=p['muted'] if disabled else p['fg'],width=round(1.5*scale),joint='curve')
            result=safe_photo_image(im.resize((w,h),Image.Resampling.LANCZOS),master=root);photos.append(result);return result
        arrow='CS.'+suffix+'.Combobox.downarrow'
        style.element_create(arrow,'image',chevron(),('disabled',chevron(True)),sticky='')
        layouts['TCombobox']=[('CS.'+suffix+'.combo',{'sticky':'nsew','children':[
            (arrow,{'side':'right','sticky':''}),
            ('Combobox.padding',{'sticky':'nsew','children':[('Combobox.textarea',{'sticky':'nsew'})]})]})]
        elem('spin',p['field'],8,'Spinbox.field',['TSpinbox'],'TSpinbox',outline=p['line'],focus=p['blue'],outer=p['panel'])
        # Preserve the Spinbox.*arrow suffixes: native ttk mouse and keyboard
        # bindings identify these elements by name, not by their image.
        def spin_chevron(up,disabled=False):
            scale=4; w,h=24,12
            im=Image.new('RGBA',(w*scale,h*scale),(0,0,0,0));d=ImageDraw.Draw(im)
            coords=[(7,8),(12,3),(17,8)] if up else [(7,3),(12,8),(17,3)]
            d.line([(x*scale,y*scale) for x,y in coords],fill=p['muted'] if disabled else p['fg'],width=round(1.5*scale),joint='curve')
            result=safe_photo_image(im.resize((w,h),Image.Resampling.LANCZOS),master=root);photos.append(result);return result
        up='CS.'+suffix+'.Spinbox.uparrow';down='CS.'+suffix+'.Spinbox.downarrow'
        for name,is_up in ((up,True),(down,False)):
            style.element_create(name,'image',spin_chevron(is_up),('disabled',spin_chevron(is_up,True)),sticky='')
        layouts['TSpinbox']=[('CS.'+suffix+'.spin',{'sticky':'nsew','children':[
            ('null',{'side':'right','sticky':'','children':[(up,{'side':'top','sticky':''}),(down,{'side':'bottom','sticky':''})]}),
            ('Spinbox.padding',{'sticky':'nsew','children':[('Spinbox.textarea',{'sticky':'nsew'})]})]})]
        cache[key]=(photos,layouts)
    for name,layout in cache[key][1].items():style.layout(name,layout)
    # Focus is rendered by the explicit Focus.* background styles below.
    # Keeping Button.focus would draw a square platform ring inside the
    # rounded control, which is visually inconsistent on Tk 9/macOS.
    nav_layout=[('Button.padding',{'sticky':'nsew','children':[
        ('Button.label',{'sticky':'nsew'})]})]
    # Every navigation state uses the one rounded image component. There is
    # no native fill and no child corner-tile layer to leave stale slivers.
    style.layout('Nav.TButton',cache[key][1]['Nav.TButton'])
    style.layout('Active.Nav.TButton',cache[key][1]['Active.Nav.TButton'])
    style.configure('Nav.TButton',borderwidth=0,relief='flat',focusthickness=1,focussolid=True,focuscolor=p['blue'])
    style.configure('Active.Nav.TButton',borderwidth=0,relief='flat',focusthickness=1,focussolid=True,focuscolor=p['fg'])
    style.map('Nav.TButton',background=[('focus',p['selection']),('pressed',p['selection']),('active',p['selection']),('disabled',p['panel'])])
    style.map('Active.Nav.TButton',background=[('focus','#095d99'),('pressed','#095d99'),('active','#095d99'),('disabled',p['field'])])
    # Focused navigation uses the same rounded image component (with its
    # focus-state outline); only one focused button is redrawn, so this does
    # not affect loaded-tab performance.
    # The active/focused item uses the rounded image component; only one
    # item is repainted, so this corrects the native rectangle artifacts
    # without affecting loaded-tab timings.
    style.layout('Focus.Nav.TButton',cache[key][1]['Nav.TButton'])
    style.layout('Active.Nav.TButton',cache[key][1]['Active.Nav.TButton'])
    style.layout('Focus.Active.Nav.TButton',cache[key][1]['Active.Nav.TButton'])
    for name,background,active in (('Focus.Nav.TButton',p['selection'],False),
                                   ('Focus.Active.Nav.TButton','#095d99',True)):
        style.configure(name,borderwidth=0,relief='flat',background=background,
                        foreground=p['fg'],focusthickness=0)
        style.map(name,background=[('pressed','#095d99' if active else p['blue']),('active','#095d99' if active else p['blue']),('disabled',p['panel'])],
                  foreground=[('disabled',p['muted'])])
    # Page panels use native background plus tiny corner tiles (Window.panel),
    # avoiding Tk 9's expensive nine-slice redraw while preserving rounded look.
    style.layout('Panel.TFrame', root._cs_base_layouts['TFrame'])


def confirmation_summary(transcript,view=None):
    """Hide only routine cache/preparation chatter; never hide warnings.

    The complete transcript is always available on the same confirmation page.
    Current profile labels come from the already validated UI snapshot.
    """
    lines=[]
    for raw in transcript.splitlines():
        line=raw.strip()
        if not line:
            if lines and lines[-1]:lines.append('')
            continue
        if re.fullmatch(r'Пакет .+: проверяю локальный кеш\.\.\.',line):continue
        if re.fullmatch(r'Пакет готов: .+ \(\d+ байт, [\d.,]+ с\)',line):continue
        m=re.fullmatch(r'(SIM [12]) → (.+)',line)
        if m and view:
            slot='kOne' if m[1]=='SIM 1' else 'kTwo'
            old=view.get('lines',{}).get(slot,{})
            if old.get('profile'):
                current=(old['profile']+' '+old.get('version','')).strip()
                line=f'{m[1]}: {current} → {m[2]}'
        lines.append(line)
    return '\n'.join(lines).strip()


def safe_cache_path(path):
    """Reject symlink ancestors, except exact macOS system aliases."""
    path=Path(path).absolute()
    for x in (path,*path.parents):
        if getattr(os.path,'isjunction',lambda _:False)(x):return False
        if not x.is_symlink():continue
        if sys.platform=='darwin' and str(x) in ('/var','/tmp','/etc') and x.resolve()==Path('/private')/x.name:continue
        return False
    return True


def cache_set_path(root, product, hardware, build, models):
    from carrier_cdn.util import board_component
    root=Path(root).absolute()
    expected=dict(models).get(product)
    if (not expected or str(hardware).casefold()!=str(expected).casefold()
            or not re.fullmatch(r'iPhone\d+,\d+',str(product))
            or not re.fullmatch(r'\d+[A-Z]\d+[a-z]?',str(build))):
        raise ValueError('Недопустимый комплект кеша')
    target=root/product/build/board_component(hardware)
    if not safe_cache_path(target) or not target.resolve().is_relative_to(root.resolve()):
        raise OSError('Небезопасный путь кеша; удаление запрещено')
    return target


def cache_inventory(cache_dir, index_dir, models):
    """Local inventory only. File presence is NOT signature validation."""
    from carrier_cdn.util import board_component
    from carrier_cdn.index import load_index, entries
    from carrier_cdn.provider import DynamicProvider
    cache_dir, index_dir=Path(cache_dir),Path(index_dir)
    def safe_dir(path):
        return path.is_dir() and not path.is_symlink()
    def safe_file(path):
        return path.is_file() and not path.is_symlink()
    if not safe_cache_path(cache_dir) or not safe_cache_path(index_dir):
        raise OSError('Небезопасный путь кеша: символическая ссылка')
    rows=[]
    for product,hardware in sorted(models):
        model_dir=cache_dir/product;board=board_component(hardware)
        if not safe_dir(model_dir):continue
        for build_dir in sorted(model_dir.iterdir()):
            build=build_dir.name
            if not safe_dir(build_dir) or not re.fullmatch(r'\d+[A-Z]\d+[a-z]?',build):continue
            board_dir=build_dir/board
            if not safe_dir(board_dir):continue
            present=set(); incomplete=0
            for version_dir in board_dir.iterdir():
                if not safe_dir(version_dir) or not re.fullmatch(r'\d+(?:\.\d+)*',version_dir.name):continue
                for entry in version_dir.iterdir():
                    if not entry.name.endswith('.bundle.entry') or not safe_dir(entry):continue
                    bundle=entry.name.removesuffix('.entry')
                    if safe_file(entry/'metadata.json') and safe_dir(entry/bundle):
                        present.add((version_dir.name,bundle))
                    else:incomplete+=1
            if not present and not incomplete:continue
            ios='—';total=None;matched=None;note='Индекс отсутствует'
            index=index_dir/f'{product}_{build}_{board}.json'
            if safe_file(index):
                try:
                    data=load_index(index);DynamicProvider._check_index(data,product,build,hardware)
                    expected={(str(r['version']),b) for b,r in entries(data)}
                    ios=str(data['ios']);total=len(expected);matched=len(present & expected)
                    note='Все записи на диске' if matched==total else 'Не все записи на диске'
                    if len(present-expected):note+='; вне индекса: '+str(len(present-expected))
                except Exception:note='Ошибка локального индекса'
            if incomplete:note+='; неполных: '+str(incomplete)
            rows.append(dict(product=product,hardware=hardware,build=build,ios=ios,count=len(present),total=total,matched=matched,note=note))
    return rows
