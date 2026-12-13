"""CarrierSelector 7.0 — desktop interface, no terminal emulator."""
from __future__ import annotations
import argparse
import time
from datetime import datetime
import json
from pathlib import Path
import gc
import queue
import sys
import threading
import weakref
import tkinter as tk
from tkinter import ttk
from tkinter.font import nametofont
import webbrowser

from gui_backend import Engine, gui_message, operation_outcome
from device_art import model_name
from gui_polish import apply_rounding, confirmation_text, read_usb_ids, read_settings, write_settings, front_image_path, open_folder, system_theme, migrate_settings, plist_safe_settings, SETTINGS_SCHEMA, safe_photo_image

from release_info import APP_VERSION, WINDOW_TITLE, verify_macos_tk, verify_frozen_macos_tk



ROOT=Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parent))
GITHUB='https://github.com/carrierselector/CarrierSelector'
SLOTS=('kOne','kTwo')
UNCHANGED='Без изменений'
THEMES={
 'dark':dict(bg='#0e1926',panel='#132335',field='#192d40',line='#304357',fg='#eef3f8',muted='#a9bacb',blue='#087bc1',selection='#134e79'),
 'light':dict(bg='#e9f0f7',panel='#ffffff',field='#f2f6fa',line='#b9c9d7',fg='#182a3c',muted='#536a80',blue='#087bc1',selection='#c6e5fa'),
}
STATUS_COLORS={
 'dark':{'waiting':'#ffc857','running':'#6cc7ff','success':'#74e2a5','error':'#ff8791','cancelled':'#b8c6d6'},
 'light':{'waiting':'#8a5a00','running':'#0b5f9e','success':'#146c43','error':'#b42336','cancelled':'#4f5f70'},
}
FOCUS_CLASSES=frozenset({
 'TButton','TCheckbutton','TRadiobutton','TCombobox','TEntry','TSpinbox',
 'TScale','Treeview','Text','Canvas','Listbox','TNotebook',
})

def applied_font_size(font,fallback):
    # Measurements belong to the font that actually drew them, not to a
    # pending setting the user has not applied yet.
    try:return int(font.actual('size'))
    except (tk.TclError,KeyError,TypeError,ValueError):return int(fallback)

class RoundedPanel(tk.Frame):
    """Native panel with a cheap Canvas rounded background.

    The canvas is a sibling behind the content children; no image labels or
    nine-slice elements overlap text, so corner rendering cannot clip content.
    """
    def __init__(self, parent, palette, padding=8, radius=12, fill=None, outer=None,
                 fill_key='panel', outer_key='bg'):
        self._fill_key=fill_key; self._outer_key=outer_key
        self._fill=fill if fill is not None else palette[fill_key]
        self._outer=outer if outer is not None else palette[outer_key]
        super().__init__(parent, bg=self._outer, padx=padding, pady=padding,
                         highlightthickness=0, borderwidth=0)
        self._palette=palette; self._radius=radius; self._padding=padding
        self._outline_key=None
        self._bg_photo=None; self._bg_item=None; self._bg_key=None; self._bg_cache={}
        self._draw_pending=False; self._draw_after=None
        self.canvas=tk.Canvas(self, bg=self._outer, highlightthickness=0,
                              borderwidth=0, takefocus=0, width=1, height=1)
        # place() coordinates are relative to Frame's content area (inside
        # padx/pady).  Negative offsets make the canvas cover the outer frame.
        self.canvas.place(x=-padding, y=-padding, width=1, height=1)
        self.canvas.tk.call('lower', self.canvas._w)
        self.bind('<Configure>', self._schedule_draw, add='+')
        self.bind('<Map>', self._schedule_draw, add='+')
        self.bind('<Destroy>', self._cancel_draw, add='+')
    def _schedule_draw(self, _event=None):
        if self._draw_pending or not self.winfo_exists():
            return
        owner=getattr(self.winfo_toplevel(),'_cs_panel_owner',None)
        if owner is not None:
            # Draw after the layout transaction has quiesced: transient
            # geometry would otherwise rasterise every panel several times.
            self._draw_pending=True
            owner._request_panel(self)
            return
        self._draw_pending=True
        try:
            self._draw_after=self.after_idle(self._flush_draw)
        except tk.TclError:
            self._draw_pending=False; self._draw_after=None
    def _cancel_draw(self, event=None):
        if event is not None and event.widget is not self:
            return
        after=self._draw_after; self._draw_after=None; self._draw_pending=False
        if after is not None:
            try:self.after_cancel(after)
            except tk.TclError:pass
    def _flush_draw(self):
        self._draw_after=None; self._draw_pending=False
        if not self.winfo_exists():
            return
        self._draw()
    def _background_image(self, width, height, radius, stroke):
        from PIL import Image, ImageDraw
        area=width*height
        # Supersampling is required for smooth edges; the logical-size image
        # is cached per geometry so page switches do not re-render it.
        scale=4 if area<=300_000 else 2
        im=Image.new('RGB',(width*scale,height*scale),self._outer)
        d=ImageDraw.Draw(im)
        box=(0,0,width*scale-1,height*scale-1)
        line=2*scale if stroke else 0
        if radius>0:
            d.rounded_rectangle(box,radius=radius*scale,fill=self._fill,outline=stroke,width=line)
        else:
            d.rectangle(box,fill=self._fill,outline=stroke,width=line)
        if scale!=1:
            im=im.resize((width,height),Image.Resampling.LANCZOS)
        return im

    def _render_background(self, width, height, radius, stroke):
        key=(width,height,radius,self._fill,self._outer,stroke)
        cached=self._bg_cache.get(key)
        if cached is None:
            cached=safe_photo_image(self._background_image(width,height,radius,stroke),
                                    master=self.canvas)
            self._bg_cache[key]=cached
            while len(self._bg_cache)>2:
                self._bg_cache.pop(next(iter(self._bg_cache)))
        return cached
    def _draw(self, _event=None, settled=False):
        if not settled and getattr(self.winfo_toplevel(),'_cs_panel_owner',None) is not None:
            self._schedule_draw()
            return
        try:
            width=max(1,self.winfo_width()); height=max(1,self.winfo_height())
            if self.canvas.winfo_width()!=width or self.canvas.winfo_height()!=height:
                self.canvas.place_configure(x=-self._padding,y=-self._padding,width=width,height=height)
            if width<3 or height<3:
                return
            radius=min(self._radius, width//2, height//2)
            stroke=self._palette[self._outline_key] if self._outline_key else None
            if not self.winfo_exists():
                return
            key=(width,height,radius,self._fill,self._outer,stroke)
            if key==self._bg_key:
                self.canvas.tk.call('lower', self.canvas._w)
                return
            photo=self._render_background(width,height,radius,stroke)
            previous=self._bg_photo
            if self._bg_item is None:
                self._bg_item=self.canvas.create_image(0,0,anchor='nw',image=photo,tags='rounded')
            else:
                self.canvas.itemconfigure(self._bg_item,image=photo)
            self._bg_photo=photo; self._bg_key=key
            if previous is not None and previous is not photo:
                # Release the replaced Tcl image now; waiting for cyclic GC
                # accumulates hundreds of images across theme switches.
                del previous
            self.canvas.tag_lower('rounded')
            self.canvas.tk.call('lower', self.canvas._w)
        except tk.TclError:
            pass
    def set_outline(self, key=None):
        if key==self._outline_key:return
        self._outline_key=key
        self._draw()
    def apply_palette(self, palette):
        self._palette=palette
        self._fill=palette[self._fill_key]; self._outer=palette[self._outer_key]
        self.configure(bg=self._outer)
        self.canvas.configure(bg=self._outer)
        self._draw()

def _confirmation_cleanup(method):
    """Restore the page and remove a partially built confirmation on failure."""
    def wrapper(self,*args,**kwargs):
        try:return method(self,*args,**kwargs)
        except BaseException:
            try:self._abort_confirmation()
            except Exception:pass
            raise
    return wrapper


class Window:
    def __init__(self, root, engine, *, autoload=True):
        self.root=root; self.engine=engine
        self.events=queue.Queue(); self.cancel=threading.Event()
        self.busy=False; self.mode=''; self.current_page='Пакеты'; self.view=None
        self.autoload=autoload; self.usb_ids=None; self.usb_probe=False; self.usb_epoch=0; self.next_retry=0.0; self.needs_refresh=False
        self.download_started=0.0; self.operation_label=''; self.pending_confirm=None; self.confirm_frame=None; self.confirm_reply=None; self.records=[]; self.choice_maps={s:{} for s in SLOTS}; self.rowmap={}; self.log=[]
        self.nav={}; self.nav_corners={}; self.controls=[]; self.pages={}; self.progress_text=tk.StringVar(master=self.root,value='Не запущена'); self.rounded_panels=[]
        self.operation_state=''; self.operation_mode=''; self.operation_stage=''; self.last_error_text=''
        self.scroll_controllers={}; self.scrollbar_targets={}; self._closing=False
        self._building=True; self._page_scroll_job=None; self._page_scroll_correction=None
        self._all_pages_job=None; self._all_pages_correction=None
        self._height_jobs={}; self._height_retries={}; self._layout_epoch={}
        self._layout_apply_pending=False
        self._scrollbar_visibility={}; self._scrollbar_jobs={}
        self._panel_dirty=set(); self._panel_job=None
        self._heading_refresh_job=None
        self.root._cs_panel_owner=self
        self._page_scroll_running=False
        self._layout_applied={}; self._layout_dirty=set()
        self._ui_traces=[]; self._viewport_fits=[]; self._fit_signature={}; self._blocked_states=None; self.confirm_requires_device=True; self.device_photo_cache={}
        self.status=tk.StringVar(master=self.root,value='Подключите один разблокированный iPhone по USB'); self.result_message=tk.StringVar(master=self.root,value='')
        self.theme_mode='system'; self.theme=tk.StringVar(master=self.root,value='light'); self.font_size=tk.IntVar(master=self.root,value=11)
        self._next_theme_probe=0.0; self._theme_probe_epoch=0; self._theme_probe_pending=False
        # Keep the scaled layout inside the available screen work area.  The
        # layout needs roughly 40 px of extra height and 22 px of extra width
        # per font point above 11.
        self._avail_w=max(320,root.winfo_screenwidth()-60)
        self._avail_h=max(240,root.winfo_screenheight()-100)
        self._compact_device=True
        by_height=11+max(0,(self._avail_h-780)//40)
        by_width=11+max(0,(self._avail_w-1200)//22)
        self.max_font=max(8,min(18,by_height,by_width))
        self.settings_path=None
        try:
            self.settings_path=engine.core.state_root()/'gui-settings.json'
            try:data=read_settings(self.settings_path)
            except FileNotFoundError:data={}
            data,migrated=migrate_settings(data)
            if migrated:
                # The next launch retries if this write fails.
                try:self._store_settings(data)
                except (OSError,TypeError,ValueError,OverflowError): pass
            if data.get('theme') in (*THEMES, 'system'): self.theme_mode=data['theme']
            self.font_size.set(max(8,min(self.max_font,int(data.get('font',11)))))
        except (OSError,ValueError,TypeError,AttributeError,OverflowError): pass
        self.theme.set(system_theme() if self.theme_mode=='system' else self.theme_mode)
        self._next_theme_probe=time.monotonic()+3
        self.style=ttk.Style(root); self.style.theme_use('clam')
        root.title(WINDOW_TITLE)
        scale=max(0,self.font_size.get()-11)
        root.geometry(f'{min(self._avail_w,1380+scale*22)}x{min(self._avail_h,840+scale*40)}')
        root.minsize(min(1024,self._avail_w),min(640,self._avail_h))
        root.protocol('WM_DELETE_WINDOW',self.close)
        # Stop Tcl callbacks before child widgets are destroyed, including when
        # a caller destroys the root directly rather than using WM_DELETE_WINDOW.
        self._destroy_root=root.destroy
        root.destroy=self._destroy_with_cleanup
        root.bind('<Destroy>',self.stop_timers,add='+')
        self.configure_style()
        self.build()
        self.show_page('Пакеты')
        self.drain_timer=root.after(40,self.drain)
        self.usb_timer=root.after(150,self.poll_usb) if autoload else None
        self._building=False
        self._apply_all_pages()
        self._sync_page_scroll()

    def configure_style(self):
        p=THEMES[self.theme.get()]; self.palette=p
        # A font change must not move the reader: anchor the first visible
        # display line, not a fraction that shifts when lines re-wrap.
        positions={}
        for widget in getattr(self,'text_widgets',[]):
            try:
                if not widget.winfo_exists():continue
                if getattr(widget,'_cs_follow',False):continue
                positions[widget]=self._journal_char_anchor(widget)
            except tk.TclError:pass
        for name in ('TkDefaultFont','TkTextFont','TkMenuFont','TkHeadingFont'):
            try: nametofont(name,root=self.root).configure(size=self.font_size.get())
            except tk.TclError: pass
        self.root.configure(bg=p['bg'])
        s=self.style
        s.configure('.',background=p['panel'],foreground=p['fg'],bordercolor=p['line'],fieldbackground=p['field'],lightcolor=p['line'],darkcolor=p['line'],font='TkDefaultFont')
        s.configure('TFrame',background=p['bg']); s.configure('Panel.TFrame',background=p['panel'],borderwidth=0,relief='flat'); s.configure('Flat.Panel.TFrame',background=p['panel'],borderwidth=0,relief='flat')
        s.configure('TLabel',background=p['panel'],foreground=p['fg']); s.configure('Muted.TLabel',foreground=p['muted']); s.configure('Title.TLabel',font=('TkDefaultFont',self.font_size.get()+5,'bold'))
        s.configure('TButton',background=p['field'],foreground=p['fg'],padding=(9,4),relief='flat')
        s.map('TButton',background=[('active',p['selection']),('disabled',p['field'])],foreground=[('disabled',p['muted'])])
        s.configure('Primary.TButton',background=p['blue'],foreground='white');s.map('Primary.TButton',background=[('active','#095d99'),('disabled',p['field'])])
        s.configure('Danger.TButton',background='#b42336',foreground='white');s.map('Danger.TButton',background=[('active','#8f1b2b'),('disabled',p['field'])])
        s.configure('Nav.TButton',anchor='w',padding=(10,5)); s.configure('Active.Nav.TButton',anchor='w',background=p['blue'],foreground='white')
        s.map('Nav.TButton',background=[('disabled',p['panel'])],foreground=[('disabled',p['muted'])])
        s.map('Active.Nav.TButton',background=[('disabled',p['field'])],foreground=[('disabled',p['muted'])])
        s.map('Primary.TButton',foreground=[('disabled',p['muted'])])
        s.map('Danger.TButton',foreground=[('disabled',p['muted'])])
        heading_font='TkHeadingFont'
        try:
            from tkinter import font as tkfont
            base_font=tkfont.nametofont('TkDefaultFont',root=self.root).actual()
            family=base_font['family']; size=self.font_size.get()+1
            # An owned automatic font name avoids Tk 9.0.4's handling of
            # reconfigured existing named fonts.
            owner=tkfont.Font(root=self.root,family=family,size=size,weight='bold')
            self._heading_font_owner=owner
            heading_font=str(owner.name)
        except Exception:
            pass
        s.configure('Treeview',background=p['field'],fieldbackground=p['field'],foreground=p['fg'],rowheight=max(34,self.font_size.get()*7),borderwidth=0,relief='flat',bordercolor=p['field'],lightcolor=p['field'],darkcolor=p['field'])
        s.configure('Catalog.Treeview',rowheight=max(28,nametofont('TkDefaultFont',root=self.root).metrics('linespace')+10))
        s.map('Treeview',background=[('selected',p['selection'])],foreground=[('selected',p['fg'])]);s.map('Treeview.Heading',background=[('active',p['field']),('pressed',p['field'])],foreground=[('active',p['fg']),('pressed',p['fg'])]);s.configure('Treeview.Heading',background=p['field'],foreground=p['fg'],font=heading_font,padding=(6,7),borderwidth=0,relief='flat',bordercolor=p['field'],lightcolor=p['field'],darkcolor=p['field'])
        s.configure('Catalog.Treeview.Heading',background=p['field'],foreground=p['fg'],font=heading_font,padding=(6,7),borderwidth=0,relief='flat',bordercolor=p['field'],lightcolor=p['field'],darkcolor=p['field'])
        s.map('Catalog.Treeview.Heading',background=[('active',p['field']),('pressed',p['field'])])
        s.configure('TCombobox',fieldbackground=p['field'],background=p['field'],foreground=p['fg'],padding=4,arrowcolor=p['fg'])
        s.map('TCombobox',fieldbackground=[('readonly',p['field']),('disabled',p['panel'])],foreground=[('readonly',p['fg']),('disabled',p['muted'])])
        s.map('TEntry',fieldbackground=[('disabled',p['panel'])],foreground=[('disabled',p['muted'])])
        s.configure('TEntry',fieldbackground=p['field'],foreground=p['fg'],insertcolor=p['fg'],padding=5)
        s.configure('TCheckbutton',background=p['panel'],foreground=p['fg'],padding=(0,4));s.map('TCheckbutton',background=[('active',p['panel'])],foreground=[('disabled',p['muted'])])
        s.configure('Reset.TCheckbutton',background=p['field'],foreground=p['fg'],padding=(0,4),font=('TkDefaultFont',self.font_size.get()+1,'bold'));s.map('Reset.TCheckbutton',background=[('active',p['field'])],foreground=[('disabled',p['muted'])])
        s.configure('Reset.TLabel',background=p['field'],foreground=p['fg']);s.configure('Selected.Reset.TLabel',background=p['field'],foreground=p['blue'],font=('TkDefaultFont',self.font_size.get(),'bold'))
        s.configure('TCombobox',arrowsize=16,arrowcolor=p['fg']);s.map('TCombobox',arrowcolor=[('disabled',p['muted']),('!disabled',p['fg'])])
        s.configure('TSpinbox',fieldbackground=p['field'],foreground=p['fg'],insertcolor=p['fg'],padding=4,arrowcolor=p['fg']);s.map('TSpinbox',foreground=[('disabled',p['muted'])])
        s.configure('Vertical.TScrollbar',background=p['line'],troughcolor=p['field'],bordercolor=p['field'],arrowcolor=p['muted'],lightcolor=p['field'],darkcolor=p['field'],arrowsize=10,gripcount=0)
        s.configure('Horizontal.TScrollbar',background=p['line'],troughcolor=p['field'],bordercolor=p['field'],arrowcolor=p['muted'],lightcolor=p['field'],darkcolor=p['field'],arrowsize=10,gripcount=0)
        for orientation in ('Vertical','Horizontal'):
            s.map(orientation+'.TScrollbar',background=[('active',p['muted'])])
        self._refresh_heading_rules()
        s.configure('Sim.TFrame',background=p['field']);s.configure('Sim.TLabel',background=p['field'],foreground=p['fg'])
        s.configure('SimTitle.TLabel',background=p['field'],foreground=p['fg'],font=('TkDefaultFont',self.font_size.get()+1,'bold'))
        s.configure('Horizontal.TProgressbar',background=p['blue'],troughcolor=p['field'])
        s.configure('Confirmation.Warning.TLabel',background=p['field'],foreground=STATUS_COLORS[self.theme.get()]['waiting'])
        self.root.option_add('*TCombobox*Listbox.background',p['field']);self.root.option_add('*TCombobox*Listbox.foreground',p['fg'])
        for key,color in STATUS_COLORS[self.theme.get()].items():
            s.configure(f'Operation.{key}.TLabel',background=p['panel'],foreground=color)
            s.configure(f'Operation.{key}.Title.TLabel',background=p['panel'],foreground=color,font=('TkDefaultFont',self.font_size.get()+2,'bold'))
        apply_rounding(self.root,s,p)
        s.layout('Flat.Panel.TFrame', self.root._cs_base_layouts['TFrame'])
        if hasattr(self,'device_canvas'):self.device_canvas.configure(bg=p['panel'])
        if hasattr(self,'note_canvas'):self.note_canvas.configure(bg=p['panel'])
        if hasattr(self,'live_log'):self.live_log.tag_configure('muted',foreground=p['muted'])
        for panel in getattr(self,'rounded_panels',[]):
            if panel.winfo_exists():panel.apply_palette(p)
        for b,info in getattr(self,'nav_corners',{}).items():
            if b.winfo_exists():self._set_nav_style(b,'Active.Nav.TButton' in str(b.cget('style')))
        for w in getattr(self,'text_widgets',[]): w.configure(bg=p['field'],fg=p['fg'],insertbackground=p['fg'])
        for widget,anchor in positions.items():
            try:self._journal_restore_anchor(widget,anchor)
            except tk.TclError:pass
        for widget in getattr(self,'text_widgets',[]):
            if getattr(widget,'_cs_follow',False) and widget.winfo_exists():
                try:widget.see('end')
                except tk.TclError:pass
        self._fit_sidebar();self._fit_device();self._fit_window();self._fit_status_bar();self._fit_catalog_viewport()
        self._fit_signature.clear()
        self._apply_all_pages()
        self._schedule_reflow()
        if hasattr(self,'tree'):
            try:
                self.star_image=self._star_for_theme()
                slot='kOne' if self.filter_slot.get()=='SIM 1' else 'kTwo'
                for iid,row in self.rowmap.items():self.tree.item(iid,image=self.star_image if slot in row['recommended'] else '')
                self._mark_active_sim()
                class _E: width=self.tree.winfo_width()
                self.resize_columns(_E())
            except tk.TclError:pass
        if getattr(self,'pages',None) and getattr(self,'current_page',None) in self.pages:
            # Restyle changes do not invalidate every ttk backing store on Tk 9.
            # Re-pack the current page so no old-theme pixels remain.
            self._display_page(self.current_page)

    def panel(self, parent, **kw):
        # Nested layout frames use the flat native background; only top-level
        # panels get a rounded Canvas background.
        nested=isinstance(parent,RoundedPanel) or (isinstance(parent,ttk.Frame) and parent.cget('style') in ('Panel.TFrame','Flat.Panel.TFrame'))
        if nested:
            return ttk.Frame(parent,style='Flat.Panel.TFrame',padding=kw.get('padding',8))
        requested=kw.get('padding',8)
        frame=RoundedPanel(parent,self.palette,padding=max(requested,13))
        self.rounded_panels.append(frame)
        return frame

    def _nav_tiles(self):
        try:
            from gui_polish import panel_corners
            p=self.palette
            specs={'normal':p['field'],'hover':p['selection'],
                   'active':p['blue'],'pressed':'#095d99','disabled':p['field']}
            return {k:panel_corners(self.root,p,8,v,p['panel']) for k,v in specs.items()}
        except Exception:
            return {}

    def _decorate_nav(self, button):
        labels=[];positions=[]
        for x,y,anchor in ((0,0,'nw'),(1,0,'ne'),(0,1,'sw'),(1,1,'se')):
            w=tk.Label(button,bg=self.palette['panel'],bd=0,highlightthickness=0)
            w.place(relx=x,rely=y,anchor=anchor);labels.append(w);positions.append((x,y,anchor))
        self.nav_corners[button]={'labels':labels,'positions':positions}
        for event in ('<Enter>','<Leave>','<ButtonPress>','<ButtonRelease>','<FocusIn>','<FocusOut>','<Configure>'):
            button.bind(event,lambda _e,b=button:self._on_nav_event(b),add='+')
        self._refresh_nav_corners(button)

    def _on_nav_event(self,button):
        active=self.nav.get(getattr(self,'current_page','')) is button
        self._set_nav_style(button,active)

    def _refresh_nav_corners(self, button):
        # Navigation is a single ttk image component; no child layers exist.
        return
        info=getattr(self,'nav_corners',{}).get(button)
        if not info or not button.winfo_exists():return
        try:
            active_style='Active.Nav.TButton' in str(button.cget('style'))
            if button.instate(['disabled']):kind='disabled'
            elif button.instate(['focus']):kind='pressed' if active_style else 'hover'
            elif active_style:
                kind='pressed' if button.instate(['pressed']) else ('active' if not button.instate(['active']) else 'pressed')
            else:
                kind='pressed' if button.instate(['pressed']) else ('hover' if button.instate(['active']) else 'normal')
            custom='Focus' in str(button.cget('style')) or active_style
            if custom:
                for label in info['labels']:
                    if label.winfo_exists():label.place_forget()
            else:
                for label,(x,y,anchor) in zip(info['labels'],info.get('positions',())):
                    if label.winfo_exists():label.place(relx=x,rely=y,anchor=anchor)
                tiles=self._nav_tiles().get(kind)
                if tiles:
                    for label,tile in zip(info['labels'],tiles):
                        if label.winfo_exists():label.configure(image=tile,bg=self.palette['panel'])
        except tk.TclError:
            pass

    def _set_nav_style(self,button,active):
        base='Active.Nav.TButton' if active else 'Nav.TButton'
        style=('Focus.'+base) if button.instate(['focus']) else base
        button.configure(style=style)
        self._refresh_nav_corners(button)

    def _device_column_width(self):
        # The device column grows much slower than the font: at 18 pt a
        # proportional width would take 130 px away from every page.
        return max(260,280+max(0,self.font_size.get()-11)*8)

    def _fit_device(self):
        if not hasattr(self,'left_area'):return
        width=self._device_column_width()
        self.left_area.configure(width=width)
        self.device_label.configure(wraplength=max(120,width-104))

    def _inside_widget(self,widget,ancestor):
        while widget is not None:
            if widget is ancestor:return True
            widget=widget.master
        return False

    def _shell_of(self,widget):
        shells={id(shell):shell for shell in getattr(self,'shells',{}).values()}
        while widget is not None:
            found=shells.get(id(widget))
            if found is not None:return found
            widget=getattr(widget,'master',None)
        return None

    def _install_focus_gate(self):
        # A single Tcl predicate keeps keyboard traversal inside the active
        # shell (and inside a modal confirmation), while preserving each
        # widget's own takefocus semantics otherwise.
        if getattr(self,'_takefocus_cmd',None) is None:
            self._takefocus_cmd=self.root.register(self._takefocus_allowed)
        originals=getattr(self,'_takefocus_originals',None)
        if originals is None:
            originals={};self._takefocus_originals=originals
        stack=[self.root]
        while stack:
            widget=stack.pop()
            try:stack.extend(widget.winfo_children())
            except tk.TclError:continue
            if widget in originals:continue
            try:
                if widget.winfo_class() not in FOCUS_CLASSES:continue
                original=str(widget.cget('takefocus'))
            except tk.TclError:continue
            if original=='0':continue
            originals[widget]=original
            try:widget.configure(takefocus=self._takefocus_cmd)
            except tk.TclError:pass

    def _forget_focus_gate(self,widget):
        originals=getattr(self,'_takefocus_originals',None)
        if not originals:return
        stack=[widget]
        while stack:
            current=stack.pop()
            originals.pop(current,None)
            try:stack.extend(current.winfo_children())
            except tk.TclError:pass

    def _takefocus_allowed(self,path):
        try:widget=self.root.nametowidget(path)
        except (KeyError,tk.TclError):return 0
        if self.pending_confirm is not None:
            return 1 if self._inside_widget(widget,self.confirm_frame) else 0
        shell=self._shell_of(widget)
        if shell is not None and shell is not getattr(self,'_active_shell',None):
            return 0
        original=self._takefocus_originals.get(widget,'')
        if original not in ('','0','1'):
            try:
                result=self.root.tk.call('uplevel','#0',original,widget._w)
                return 1 if str(result).strip().lower() not in ('','0','false','no') else 0
            except tk.TclError:pass
        try:
            if widget.winfo_class() in ('TButton','TCheckbutton','TRadiobutton','TCombobox',
                                        'TEntry','TSpinbox','TScale','TNotebook'):
                if widget.cget('state')=='disabled':return 0
            return 1 if widget.winfo_viewable() else 0
        except tk.TclError:return 0

    def _focusable_controls(self,frame):
        found=[];stack=[frame]
        while stack:
            widget=stack.pop(0)
            try:children=widget.winfo_children()
            except tk.TclError:continue
            for child in children:
                try:
                    if child.winfo_class() in FOCUS_CLASSES and child.winfo_viewable():
                        disabled=('state' in child.keys() and child.cget('state')=='disabled')
                        if str(child.cget('takefocus'))!='0' and not disabled:
                            found.append(child)
                except (tk.TclError,TypeError):pass
                stack.append(child)
        return found

    def _remember_focus(self):
        try:self._pre_confirm_focus=self.root.focus_get()
        except tk.TclError:self._pre_confirm_focus=None

    def _restore_focus(self):
        focus=getattr(self,'_pre_confirm_focus',None)
        self._pre_confirm_focus=None
        if focus is not None:
            try:
                if focus.winfo_exists() and focus.winfo_viewable():
                    focus.focus_set();return
            except tk.TclError:pass
        button=self.nav.get(self.current_page)
        if button is not None:
            try:button.focus_set()
            except tk.TclError:pass

    def _restore_footer(self):
        footer=getattr(self,'_hidden_footer',None)
        self._hidden_footer=None
        if footer is None:return
        try:
            body=getattr(self,'page_bodies',{}).get(self.current_page)
            if footer.winfo_exists() and not footer.winfo_manager():
                footer.pack(side='bottom',fill='x',pady=(8,0),before=body)
        except tk.TclError:
            pass

    def _confirmation_tab(self,backward):
        if self.pending_confirm is None or self.confirm_frame is None:return None
        widgets=self._focusable_controls(self.confirm_frame)
        if not widgets:return 'break'
        try:current=self.root.focus_get()
        except tk.TclError:current=None
        try:index=widgets.index(current)
        except ValueError:index=None
        if index is None:target=widgets[-1] if backward else widgets[0]
        else:target=widgets[(index+(-1 if backward else 1))%len(widgets)]
        try:target.focus_set()
        except tk.TclError:pass
        return 'break'

    def _move_focus_out(self,shell):
        if shell is None:return
        try:focus=self.root.focus_get()
        except tk.TclError:focus=None
        if focus is None or self._shell_of(focus) is not shell:return
        button=self.nav.get(self.current_page)
        if button is not None:
            try:button.focus_set()
            except tk.TclError:pass

    def _on_focus_reveal(self,event):
        if self.pending_confirm is not None:return
        widget=getattr(event,'widget',None)
        if widget is None:return
        shell=self._shell_of(widget)
        if shell is None or shell is not getattr(self,'_active_shell',None):return
        page_host=None;current=widget
        while current is not None and current is not shell:
            if current in getattr(self,'page_hosts',{}).values():
                page_host=current;break
            current=current.master
        if page_host is None:return
        canvas=None
        for name,host in self.page_hosts.items():
            if host is page_host:canvas=self.page_canvases[name];break
        if canvas is None:return
        try:
            top=widget.winfo_rooty()-page_host.winfo_rooty()
            bottom=top+max(1,widget.winfo_height())
            height=max(1,page_host.winfo_height(),page_host.winfo_reqheight())
            first,last=canvas.yview()
            span=(last-first)*height
            visible_top=first*height
            visible_bottom=last*height
            if top>=visible_top and bottom<=visible_bottom:return
            if top<visible_top:
                fraction=(top-8)/height
            else:
                fraction=(bottom-span+8)/height
            target=max(0.0,min(max(0.0,1.0-(last-first)),fraction))
            canvas.yview_moveto(target)
        except tk.TclError:pass

    def _fit_sim(self,slot,width):
        for label in (self.sim_titles[slot],self.sim_labels[slot]):
            wrap=max(80,width-16)
            if int(label.cget('wraplength') or 0)!=wrap:label.configure(wraplength=wrap)

    def _fit_catalog_viewport(self):
        if not hasattr(self,'catalog_viewport'):return
        # Treeview requests the total width of its columns. Keep that width
        # inside the table's own horizontal scrollbar, not the whole page.
        rowheight=int(self.style.lookup('Catalog.Treeview','rowheight') or 30)
        self.catalog_viewport.configure(width=1,height=rowheight*2+32)
        if hasattr(self,'note_canvas'):self.note_canvas.configure(height=2*nametofont('TkDefaultFont',root=self.root).metrics('linespace')+4)

    def _fit_window(self):
        if not hasattr(self,'root'):return
        scale=max(0,self.font_size.get()-11)
        width=min(self._avail_w,1024+scale*22)
        height=min(self._avail_h,640+scale*40)
        self.root.minsize(width,height)
        # Before the first map Tk reports 1x1, not the requested geometry.
        # Do not overwrite the larger startup size with the minimum.
        if self.root.winfo_ismapped() and (self.root.winfo_width()<width or self.root.winfo_height()<height):
            self.root.geometry(f'{max(width,self.root.winfo_width())}x{max(height,self.root.winfo_height())}')

    def _fit_sidebar(self):
        if not hasattr(self,'sidebar') or not self.sidebar.winfo_exists():return
        font=nametofont('TkDefaultFont',root=self.root)
        labels=['CarrierSelector','Сброс привязок','GitHub ↗',*self.nav.keys()]
        width=max(240,max(font.measure(str(x)) for x in labels)+60)
        self.sidebar.configure(width=width)

    def title(self,parent,text): return ttk.Label(parent,text=text,style='Title.TLabel')
    def page_title(self,parent,text):
        # Page headings wrap at the viewport width instead of forcing the
        # whole work area into horizontal scrolling on narrow or large-font
        # layouts (Linux Tk fonts are measurably wider than Aqua's).
        return self._adaptive_wrap(self.title(parent,text),parent,source=self.host_canvas)
    def btn(self,parent,text,command,*,primary=False,guard=False,danger=False):
        style='Danger.TButton' if danger else ('Primary.TButton' if primary else 'TButton')
        w=ttk.Button(parent,text=text,command=command,style=style)
        if guard:self.controls.append(w)
        return w
    def watch(self,var,callback):
        self._ui_traces.append((var,var.trace_add('write',callback)))

    def choice_buttons(self,parent,var,choices):
        buttons={}
        for value,label in choices:
            button=self.btn(parent,label,lambda v=value:var.set(v),guard=True)
            button.pack(side='left',fill='x',expand=True,padx=(0,4));buttons[value]=button
        def sync(*_):
            for value,button in buttons.items():
                button.configure(style='Primary.TButton' if var.get()==value else 'TButton')
        self.watch(var,sync);sync()
        return buttons

    def fit_width(self,event,frame,page,pad):
        # Always budget from the view width. A child's own requested or even
        # allocated width can be inflated by the content being fitted, which
        # would make every reflow decision circular.
        width=self.page_canvases[page].winfo_width()
        return width-pad if width>20 else 0

    def wrapped_label(self,text,max_width,font,*,inset=None):
        # ttk buttons cannot wrap text; fold long labels at spaces (and inside
        # a single word when it alone exceeds the budget) so one button never
        # forces the page wider than its viewport.  A caller that already
        # measured the button insets passes them instead of the 10% margin.
        max_width=(max(1,int(max_width)-int(inset)) if inset is not None
                   else int(max_width*0.9))
        words=[]
        for word in str(text).split():
            while word and font.measure(word)>max_width:
                cut=len(word)
                while cut>1 and font.measure(word[:cut])>max_width:
                    cut-=1
                words.append(word[:cut]); word=word[cut:]
            if word: words.append(word)
        lines=[]; current=''
        for word in words:
            candidate=f'{current} {word}' if current else word
            if not current or font.measure(candidate)<=max_width:
                current=candidate
            else:
                lines.append(current); current=word
        if current: lines.append(current)
        return '\n'.join(lines or [str(text)])

    def fit_choice_row(self,frame,buttons,width):
        # Side-by-side choice buttons overflow narrow pages at large fonts; a
        # stack keeps every label readable without widening the page. Return
        # the width this row needs in the chosen layout, never the frame's
        # current request (framework minimum widths make it inflate).
        items=[button for button in buttons.values() if button.winfo_exists()]
        if not items or width<=20:return 0
        need=sum(button.winfo_reqwidth() for button in items)+4*len(items)
        stacked=need>width
        for button in items:
            want='top' if stacked else 'left'
            if button.pack_info().get('side')!=want:
                button.pack_configure(side=want,fill='x',expand=not stacked,
                                      pady=(0,2) if stacked else 0)
        return max(button.winfo_reqwidth() for button in items) if stacked else need

    def copy_text(self,text):
        self.root.clipboard_clear();self.root.clipboard_append(str(text))

    def text_area(self,parent):
        frame=RoundedPanel(parent,self.palette,padding=6,radius=12,
                           fill_key='field',outer_key='panel')
        self.rounded_panels.append(frame)
        # width=1 keeps the text from forcing its 36-column preferred size on
        # the scrollable page: the grid cell decides the visible width.
        t=tk.Text(frame,wrap='word',font='TkTextFont',height=6,width=1,bg=self.palette['field'],fg=self.palette['fg'],relief='flat',borderwidth=0,highlightthickness=0,padx=12,pady=10,state='disabled')
        scroll=ttk.Scrollbar(frame,command=t.yview);t.configure(yscrollcommand=lambda a,b:self.auto_scroll(scroll,a,b))
        self._register_scroll(t,'y')
        self.scrollbar_targets[scroll]=t
        t.grid(row=0,column=0,sticky='nsew');scroll.grid(row=0,column=1,sticky='ns');frame.columnconfigure(0,weight=1);frame.rowconfigure(0,weight=1)
        self.text_widgets.append(t);return frame,t
    def set_text(self,t,text):t.configure(state='normal');t.delete('1.0','end');t.insert('1.0',text);t.configure(state='disabled')

    def _journal_attach(self,text):
        """Follow the newest entries unless the reader scrolled away."""
        text._cs_follow=True;text._cs_follow_job=None;text._cs_follow_check=None;text._cs_scrolling=False
        def user_scroll(_event=None):self._journal_note_user(text)
        for sequence in ('<MouseWheel>','<Shift-MouseWheel>','<Button-4>','<Button-5>',
                         '<Button-6>','<Button-7>','<TouchpadScroll>','<Shift-TouchpadScroll>',
                         '<Prior>','<Next>','<Home>','<End>','<Up>','<Down>','<KeyRelease>'):
            try:text.bind(sequence,user_scroll,add='+')
            except tk.TclError:pass
        text.bind('<Configure>',lambda e,t=text:self._journal_resized(t),add='+')
        text.bind('<Destroy>',lambda e,t=text:self._journal_cancel(t),add='+')
        for child in text.master.winfo_children():
            if isinstance(child,ttk.Scrollbar):
                child.configure(command=lambda *a,t=text:self._journal_scroll(t,*a))
    def _journal_note_user(self,text):
        if not hasattr(text,'_cs_follow'):return
        # A scroll event is a user action: suppress following until the
        # resulting position is known, so a log batch arriving first cannot
        # yank the view back to the end.
        text._cs_scrolling=True
        pending=getattr(text,'_cs_follow_job',None)
        if pending is not None:
            try:text.after_cancel(pending)
            except tk.TclError:pass
            text._cs_follow_job=None
        if getattr(text,'_cs_follow_check',None) is not None:
            try:text.after_cancel(text._cs_follow_check)
            except tk.TclError:pass
        try:text._cs_follow_check=text.after_idle(lambda t=text:self._journal_check(t))
        except tk.TclError:text._cs_follow_check=None
    def _journal_scroll(self,text,*args):
        self._journal_note_user(text)
        try:text.yview(*args)
        except tk.TclError:return
    def _journal_check(self,text):
        text._cs_follow_check=None;text._cs_scrolling=False
        try:text._cs_follow=text.yview()[1]>=.999
        except tk.TclError:pass
    def _journal_resized(self,text):
        if getattr(text,'_cs_follow',True):self._journal_follow(text)
    def _journal_follow(self,text):
        if not getattr(text,'_cs_follow',True):return
        if getattr(text,'_cs_follow_job',None) is not None:return
        try:text._cs_follow_job=text.after_idle(lambda t=text:self._journal_flush(t))
        except tk.TclError:text._cs_follow_job=None
    def _journal_flush(self,text):
        text._cs_follow_job=None
        if getattr(text,'_cs_scrolling',False):return
        try:
            if getattr(text,'_cs_follow',True) and text.winfo_exists():text.see('end')
        except tk.TclError:pass
    def _journal_char_anchor(self,text):
        # Anchor the visible display line, not a yview fraction: appending
        # entries changes fractions, while the same line keeps the reader's
        # place. A sub-line pixel offset is not stable across Text paddings.
        try:
            index=text.index('@0,0 display linestart')
            count=text.count('1.0',index,'chars')
            chars=int(count[0] if isinstance(count,tuple) else count)
            return (chars,0)
        except (tk.TclError,TypeError,ValueError):return None
    @staticmethod
    def _journal_adjust_anchor(chars,start,deleted):
        # Only anchors after the deleted region move; an anchor inside it
        # clamps to the deletion point, and an anchor before it (the saved
        # journal) stays attached to its text.
        if deleted<=0:return chars
        if chars>=start+deleted:return chars-deleted
        if chars>=start:return start
        return chars
    def _journal_restore_anchor(self,text,anchor):
        if anchor is None:return
        chars,_offset=anchor
        try:
            text.yview(text.index(f'1.0 + {max(0,chars)} chars'))
        except tk.TclError:pass
    @staticmethod
    def _journal_overlap(previous,entries):
        if not previous or not entries:return 0
        if len(entries)>=len(previous) and entries[:len(previous)]==previous:
            return len(previous)
        limit=min(len(previous),len(entries))
        for removed in range(1,limit+1):
            keep=len(previous)-removed
            if keep<=0:break
            if previous[removed:]==entries[:keep]:return keep
        return 0
    def _journal_cancel(self,text):
        for attr in ('_cs_follow_job','_cs_follow_check'):
            job=getattr(text,attr,None)
            if job is not None:
                try:text.after_cancel(job)
                except tk.TclError:pass
                setattr(text,attr,None)

    def _fit_status_bar(self):
        if not hasattr(self,'status_bar'):return
        # Reserve two lines even when idle, so progress and confirmations do
        # not change the page geometry. The full message remains in status/log.
        height=max(self.status_refresh.winfo_reqheight(),2*nametofont('TkDefaultFont',root=self.root).metrics('linespace')+9)+2*self.status_bar._padding
        self.status_bar.configure(height=height)
        self._fit_status_text()

    def _adaptive_wrap(self,label,host,pad=40,source=None):
        # Wrap against the viewport, never against the label's own container:
        # a container sized by this label would otherwise keep asking for the
        # old width and defeat the adaptive layout.
        source=source or host
        def fit(_event=None):
            try:
                width=source.winfo_width()
                if width>1:
                    value=max(200,width-pad)
                    if int(float(label.cget('wraplength') or 0))!=value:
                        label.configure(wraplength=value)
            except tk.TclError:pass
        source.bind('<Configure>',fit,add='+')
        self._on_viewport(fit)
        fit()
        return label
    def _schedule_reflow(self):
        self._sync_page_scroll()

    def _on_viewport(self,fit):
        # Reflow decisions depend on the width of the page's own canvas, not
        # on the frame being reflowed (its request is what we are correcting).
        context=getattr(self,'_page_context',None)
        self._viewport_fits.append((context,fit))
        # Canvas triggers are installed once per page after the shells exist;
        # individual fits never bind to a canvas, so a page context captured
        # during the build cannot attach a fit to the wrong viewport.
    def _measure_text(self,text,limit=None):
        """Measure in short chunks; Tk 9.0.4 misreports very long strings."""
        font=nametofont('TkDefaultFont',root=self.root)
        total=0
        for start in range(0,len(text),64):
            total+=font.measure(text[start:start+64])
            if limit is not None and total>limit:
                break
        return total
    def _schedule_status_fit(self,*_args):
        # Run once immediately and once after geometry settles: a label that
        # is still 1 px wide must not accept an untruncated status message.
        self._fit_status_text()
        job=getattr(self,'_status_fit_job',None)
        if job is not None:
            try:self.root.after_cancel(job)
            except tk.TclError:pass
        try:self._status_fit_job=self.root.after_idle(self._status_fit_idle)
        except tk.TclError:self._status_fit_job=None
    def _status_fit_idle(self):
        self._status_fit_job=None
        self._fit_status_text()
    def _fit_status_text(self,*_args):
        label=self.status_label
        # Use the fixed status body allocation; the label itself may have
        # been widened by the previous long text.
        width=self.status_body.winfo_width()-8
        if width<=0:return
        font=nametofont('TkDefaultFont',root=self.root)
        remaining=' '.join(self.status.get().split())
        lines=[]
        def fits(text,limit):
            return self._measure_text(text,limit)<=limit
        def prefix(text,limit):
            lo,hi=0,len(text)
            while lo<hi:
                mid=(lo+hi+1)//2
                if self._measure_text(text[:mid])<=limit:lo=mid
                else:hi=mid-1
            return lo
        for index in range(2):
            if fits(remaining,width):
                lines.append(remaining);break
            suffix='…' if index==1 else ''
            end=prefix(remaining,max(0,width-font.measure(suffix)))
            boundary=remaining.rfind(' ',0,end+1)
            if boundary>0:end=boundary
            lines.append(remaining[:end].rstrip()+suffix)
            remaining=remaining[end:].lstrip()
        shown='\n'.join(lines)
        if label.cget('text')!=shown:label.configure(text=shown)

    def build(self):
        self.text_widgets=[]
        layout=ttk.Frame(self.root,padding=10);layout.pack(fill='both',expand=True)
        sidebar=self.panel(layout,padding=8);sidebar.pack(side='left',fill='y',padx=(0,8))
        self.sidebar=sidebar;sidebar.pack_propagate(False);self._fit_sidebar()
        try:
            from PIL import Image, ImageTk
            with Image.open(ROOT/'assets/logo-rounded-2x.png') as im:
                im=im.convert('RGBA'); im.thumbnail((64,64),Image.Resampling.LANCZOS)
                self.logo=safe_photo_image(im, self.root)
            ttk.Label(sidebar,image=self.logo).pack(pady=(8,6))
        except (tk.TclError,OSError,ValueError):pass
        self.title(sidebar,'CarrierSelector').pack(pady=(2,10))
        names=['Пакеты','RESET','Загрузка пакетов','Управление кешем','APN и MMS','Журнал операций','Настройки','О программе']
        for name in names:
            b=ttk.Button(sidebar,text='Сброс привязок' if name=='RESET' else name,command=lambda n=name:self.show_page(n),style='Nav.TButton');b.pack(fill='x',pady=2);self.nav[name]=b
            # Mouse selection keeps the blue active fill without the native
            # focus ring; keyboard focus still shows it after Tab.
            b.bind('<Button-1>',lambda _e:self.root.after_idle(self.root.focus_set),add='+')
        ttk.Button(sidebar,text='GitHub ↗',command=lambda:webbrowser.open(GITHUB),style='Nav.TButton').pack(side='bottom',fill='x',pady=4,before=next(iter(self.nav.values())))
        main=ttk.Frame(layout);main.pack(side='left',fill='both',expand=True);self.main=main
        top=self.status_bar=self.panel(main,padding=10);top.pack(fill='x',pady=(0,8))
        top.pack_propagate(False)
        self.status_refresh=self.btn(top,'Обновить устройство',self.refresh,guard=True);self.status_refresh.pack(side='right')
        status_body=ttk.Frame(top,style='Flat.Panel.TFrame');status_body.pack(side='left',fill='both',expand=True,padx=(0,8));self.status_body=status_body
        self.status_label=ttk.Label(status_body,text=self.status.get(),style='Muted.TLabel',font='TkDefaultFont',width=1,justify='left');self.status_label.pack(fill='x',expand=True)
        self.status_label.bind('<Configure>',self._fit_status_text,add='+')
        self._status_trace=self.status.trace_add('write',self._schedule_status_fit)
        self._fit_status_bar()
        # One layout mechanism for all tabs: the device/journal column is a
        # permanent left column spanning the whole work area, independent of
        # the active page; the right deck holds the eight persistent shells
        # (page body plus its own bottom panel).
        self.work=ttk.Frame(main);self.work.pack(fill='both',expand=True)
        self.left_area=ttk.Frame(self.work,width=288);self.left_area.pack(side='left',fill='y')
        self.left_area.pack_propagate(False)
        self.deck=ttk.Frame(self.work);self.deck.pack(side='left',fill='both',expand=True,padx=(8,0))
        self.build_device_journal(self.left_area)
        self.shells={};self.page_canvases={};self.page_hosts={}
        self.page_host_windows={};self.page_vscrolls={};self.page_hscrolls={}
        self.page_bodies={};self.page_footer_frames={}
        self._page_builders={
            'Пакеты':self.build_packages,
            'RESET':lambda:self.build_action('RESET'),
            'Загрузка пакетов':self.build_download,
            'Управление кешем':self.build_cache,
            'APN и MMS':self.build_help,
            'Журнал операций':self.build_log,
            'Настройки':self.build_settings,
            'О программе':self.build_about,
        }
        self._make_shells()
        for name,builder in self._page_builders.items():
            self._enter_shell(name)
            builder()
        self._install_focus_gate()
        self.root.bind_all('<FocusIn>',self._on_focus_reveal,add='+')
        self._fit_device()
        self.update_controls()
        for page,canvas in self.page_canvases.items():
            canvas.bind('<Configure>',
                        lambda _e,p=page:self._schedule_reflow(p),
                        add='+')
        self._install_wheel_bindings(self.root)
        self.root.bind_all('<MouseWheel>',self._global_wheel,add='+')
        self.root.bind_all('<Shift-MouseWheel>',lambda e:self._global_wheel(e,True),add='+')
        if float(tk.TkVersion)>=9.0:
            self.root.bind_all('<TouchpadScroll>',self._global_touchpad,add='+')
            self.root.bind_all('<Shift-TouchpadScroll>',self._global_touchpad,add='+')
        for sequence in ('<Button-4>','<Button-5>','<Button-6>','<Button-7>'):
            try:self.root.bind_all(sequence,self._global_wheel,add='+')
            except tk.TclError:pass  # Tk 8.6 may reject buttons 6/7.

    def _register_scroll(self, widget, *axes):
        controllers={'widget':widget, 'remainder':{}}
        if 'y' in axes:
            controllers['y']=widget.yview
            controllers['y_scroll']=lambda n,u='units',w=widget:w.yview_scroll(n,u)
        if 'x' in axes:
            controllers['x']=widget.xview
            controllers['x_scroll']=lambda n,u='units',w=widget:w.xview_scroll(n,u)
        self.scroll_controllers[widget]=controllers

    def _page_hscrollbar(self, first, last):
        try:
            self.host_hscroll.set(first,last)
            self._request_scrollbar(self.host_hscroll,
                                    not (float(first)<=0.0 and float(last)>=1.0))
        except (tk.TclError,ValueError):pass

    def _page_scrollbar(self, first, last):
        try:
            self.host_scroll.set(first,last)
            self._request_scrollbar(self.host_scroll,
                                    not (float(first)<=0.0 and float(last)>=1.0))
        except (tk.TclError,ValueError):
            pass

    def _layout_ready(self):
        return (getattr(self,'root',None) is not None
                and not getattr(self,'_building',True)
                and not getattr(self,'_closing',True)
                and not getattr(self,'_destroyed',False))

    def invalidate_layout(self,page=None):
        page=page or self.current_page
        self._layout_epoch[page]=self._layout_epoch.get(page,0)+1
        self._fit_signature.pop(page,None)
        self._layout_dirty.add(page)
        if page==self.current_page:
            self._schedule_reflow(page)
        else:
            self._apply_all_pages()

    def _schedule_reflow(self,page=None):
        # Configure-driven path: only a changed view signature, a missing fit
        # signature or an explicit content invalidation schedules work.
        # Scrollbar show/hide changes the canvas height and must not retrigger
        # the layout.
        if not self._layout_ready() or self._page_scroll_running:
            return
        page=page or self.current_page
        canvas=self.page_canvases.get(page)
        if canvas is None:
            return
        host=self.page_hosts[page]
        width=max(1,canvas.winfo_width(),host.winfo_reqwidth())
        height=max(1,canvas.winfo_height(),host.winfo_reqheight())
        signature=(width,height,int(self.font_size.get()),self.theme.get())
        fit_signature=(max(1,canvas.winfo_width()),
                       int(self.font_size.get()),self.theme.get())
        if (page not in self._layout_dirty
                and self._layout_applied.get(page)==signature
                and self._fit_signature.get(page)==fit_signature):
            return
        if page!=self.current_page:
            # An unmounted page keeps a stored invalidation; its geometry is
            # applied when show_page mounts it.
            self._layout_dirty.add(page)
            return
        self._sync_page_scroll()

    def _apply_all_pages(self):
        # Hidden shells stay unmounted: only remember that their layout is
        # stale. Eager geometry for all pages turns every font change into a
        # Configure storm across the whole widget tree.
        if not self._layout_ready():
            return
        current=self.current_page
        self._layout_dirty.update(name for name in self.page_canvases
                                  if name!=current)

    def _sync_page_scroll(self):
        # Explicit request (tests, invalidation, direct layout changes): one
        # apply plus at most one correction, whatever the cached signature.
        if not self._layout_ready() or self._page_scroll_running:
            return
        if self._page_scroll_job is None:
            self._page_scroll_job=self.root.after_idle(self._apply_active_page)

    def _apply_active_page(self, correction=False):
        if correction:self._page_scroll_correction=None
        else:self._page_scroll_job=None
        if not self._layout_ready() or self._page_scroll_running:
            return
        self._page_scroll_running=True
        try:
            page=self.current_page
            canvas=self.page_canvases.get(page)
            if canvas is None:return
            self._reflow_page(page)
            self._apply_canvas_scroll(canvas,self.page_hosts[page],
                                      self.page_host_windows[page])
        except tk.TclError:
            return
        finally:
            self._page_scroll_running=False
        if self._layout_apply_pending:
            self._layout_apply_pending=False
            if self._page_scroll_job is None:
                # A timer turn guarantees Tk has processed the new requests
                # produced by the fits before geometry is read again.
                self._page_scroll_job=self.root.after(
                    1,self._apply_active_page)
        if not correction and self._layout_ready() and self._page_scroll_correction is None:
            self._page_scroll_correction=self.root.after(
                1,lambda:self._apply_active_page(True))

    def _install_wheel_bindings(self, widget):
        sequences=['<MouseWheel>','<Shift-MouseWheel>',
                   '<Button-4>','<Button-5>','<Button-6>','<Button-7>']
        if float(tk.TkVersion)>=9.0:
            sequences += ['<TouchpadScroll>','<Shift-TouchpadScroll>']
        for sequence in sequences:
            try:
                if sequence=='<Shift-MouseWheel>':
                    handler=lambda e:self._on_scroll_event(e,True)
                elif sequence in ('<TouchpadScroll>','<Shift-TouchpadScroll>'):
                    handler=self._on_touchpad_scroll
                else:
                    handler=self._on_scroll_event
                widget.bind(sequence,handler)
            except tk.TclError:pass
        for child in widget.winfo_children():
            self._install_wheel_bindings(child)

    @staticmethod
    def _shift_down(event):
        return bool(int(getattr(event,'state',0)) & 0x0001)

    def _scroll_target(self, widget, horizontal):
        if widget in getattr(self,'scrollbar_targets',{}):
            widget=self.scrollbar_targets[widget]
        current=widget
        while current is not None:
            ctl=self.scroll_controllers.get(current)
            if ctl:
                axis='x' if horizontal else 'y'
                if axis in ctl:
                    try:
                        first,last=ctl[axis]()
                    except tk.TclError:
                        first,last=0.0,1.0
                    if not (float(first)<=0.0 and float(last)>=1.0):
                        return ctl,axis
            current=current.master
        return None,None

    def _global_wheel(self, event, horizontal=False):
        # Some Tk/macOS trackpad deliveries target the toplevel rather than the
        # widget under the pointer. Route those through the same innermost
        # scroll controller, without touching the native scrollbar commands.
        try:
            target=self.root.winfo_containing(event.x_root,event.y_root)
        except (AttributeError,tk.TclError):
            target=None
        if target is None:return None
        return self._on_scroll_event(
            type('ScrollEvent',(),{'widget':target,'num':getattr(event,'num',None),
                                   'state':getattr(event,'state',0),
                                   'delta':getattr(event,'delta',0)})(),
            horizontal)

    def _touchpad_deltas(self, event):
        packed=int(getattr(event,'delta',0))
        try:
            # Tk 9's built-in splitter is authoritative for the packed %D.
            dx,dy=self.root.tk.splitlist(self.root.tk.call('::tk::PreciseScrollDeltas',packed))
            return int(dx),int(dy)
        except (tk.TclError,TypeError,ValueError):
            # Tk 8.6 fallback (TouchpadScroll is not expected there).
            packed &= 0xffffffff
            if packed >= 0x80000000:packed -= 0x100000000
            dx=packed >> 16
            low=packed & 0xffff
            return dx, low if low < 0x8000 else low - 0x10000

    def _scroll_pixels(self, ctl, axis, delta):
        if not delta:return False
        widget=ctl['widget']
        # Horizontal gestures need more travel in the wide catalogue. Canvas
        # scrolling and Treeview horizontal scrolling use absolute fractions,
        # avoiding unit quantisation and the one-step-per-event fallback.
        pixels=-int(delta)*(2 if axis=='x' else 1)
        try:
            first,last=map(float,ctl[axis]())
            if isinstance(widget,tk.Canvas):
                region=tuple(map(float,widget.tk.splitlist(widget.cget('scrollregion'))))
                if len(region)!=4:return False
                span=region[2]-region[0] if axis=='x' else region[3]-region[1]
                if span<=0:return False
                getattr(widget,axis+'view_moveto')(max(0.0,min(1.0-(last-first),first+pixels/span)))
                return True
            if isinstance(widget,ttk.Treeview):
                if axis=='x':
                    displayed=tuple(map(str,widget.tk.splitlist(widget.cget('displaycolumns'))))
                    if displayed==('#all',):
                        displayed=tuple(map(str,widget.tk.splitlist(widget.cget('columns'))))
                    span=sum(int(widget.column(c,'width')) for c in displayed)
                    shown=tuple(map(str,widget.tk.splitlist(widget.cget('show'))))
                    if 'tree' in shown:
                        span+=int(widget.column('#0','width'))
                    if span<=0:return False
                    widget.xview_moveto(max(0.0,min(1.0-(last-first),first+pixels/span)))
                    return True
                # Tk 9 Treeview vertical positioning is row-based. Accumulate
                # small deltas, preserving magnitude; never turn each event
                # into a full row. Drop stale momentum on reversal or at edges.
                remainder=ctl['remainder']
                if (pixels<0 and first<=0.0) or (pixels>0 and last>=1.0):
                    remainder.pop(axis,None)
                    return True
                previous=remainder.get(axis,0)
                if previous*pixels<0:previous=0
                try:
                    rowheight=int(self.style.lookup(widget.cget('style') or 'Treeview','rowheight') or 20)
                except (ValueError,TypeError):rowheight=20
                rowheight=max(1,rowheight)
                total=previous+pixels
                units=int(total/rowheight)
                remainder[axis]=total-units*rowheight
                if units:widget.yview_scroll(units,'units')
                return True
            # Tk 9 Text supports native pixel scrolling, including variable
            # line heights. Use the actual signed delta, not a unit fallback.
            if isinstance(widget,tk.Text):
                ctl[axis+'_scroll'](pixels,'pixels')
                return True
        except (tk.TclError,ValueError,TypeError):
            return False
        return False

    def _on_touchpad_scroll(self, event):
        dx,dy=self._touchpad_deltas(event)
        widget=getattr(event,'widget',None)
        moved=False
        if dx:
            ctl,axis=self._scroll_target(widget,True)
            if ctl is not None:
                moved=self._scroll_pixels(ctl,axis,dx) or moved
                if moved:self._journal_note_user(ctl.get('widget'))
        if dy:
            ctl,axis=self._scroll_target(widget,False)
            if ctl is not None:
                moved=self._scroll_pixels(ctl,axis,dy) or moved
                if moved:self._journal_note_user(ctl.get('widget'))
        return 'break' if moved else None

    def _global_touchpad(self,event):
        try:widget=self.root.winfo_containing(event.x_root,event.y_root)
        except (AttributeError,tk.TclError):widget=None
        if widget is None:return None
        return self._on_touchpad_scroll(type('TouchEvent',(),{
            'widget':widget,'delta':getattr(event,'delta',0),'serial':getattr(event,'serial',0)})())

    def _on_scroll_event(self, event, horizontal_override=False):
        num=getattr(event,'num',None)
        # Tk 9 reports wheel buttons as 8..11 for synthetic <Button-4..7> and
        # remapped X11 wheel events; both ranges mean the same four directions.
        horizontal=bool(horizontal_override or num in (6,7,10,11) or self._shift_down(event))
        ctl,axis=self._scroll_target(getattr(event,'widget',None),horizontal)
        if ctl is None:
            return None
        if num in (4,8,6,10):
            amount=-1
        elif num in (5,9,7,11):
            amount=1
        else:
            delta=getattr(event,'delta',0) or 0
            if delta==0:return None
            amount=-1 if delta>0 else 1
        ctl['remainder'].pop(axis,None)
        try:ctl[axis+'_scroll'](amount,'units')
        except tk.TclError:return None
        self._journal_note_user(ctl.get('widget'))
        return 'break'

    def _key_scroll(self, amount):
        try:self.host_canvas.yview_scroll(amount,'units');return 'break'
        except tk.TclError:return None

    def page(self,name):
        p=ttk.Frame(self.page_host);self.pages[name]=p
        p.pack(fill='both',expand=True)
        return p
    def show_page(self,name):
        # Only a modal confirmation owns navigation. Background read/fetch/
        # download/cache work and safe writes do not make tabs unavailable.
        if self.pending_confirm is not None or (self.busy and self.mode=='write'):return
        self._display_page(name)
    def _make_shells(self):
        footer_pages=('Пакеты','RESET','Загрузка пакетов','Управление кешем','APN и MMS')
        for name in self._page_builders:
            shell=ttk.Frame(self.deck)
            shell.place(x=0,y=0,relwidth=1,relheight=1)
            footer=ttk.Frame(shell)
            if name in footer_pages:
                # Bottom panels live only in the right work area and keep the
                # approved 8 px gap above them.
                footer.pack(side='bottom',fill='x',pady=(8,0))
                if name=='Пакеты': self.package_footer=footer
                else: self.page_footer_frames[name]=footer
            body=ttk.Frame(shell);body.pack(fill='both',expand=True)
            host=ttk.Frame(body);host.pack(fill='both',expand=True)
            host.rowconfigure(0,weight=1);host.columnconfigure(0,weight=1)
            canvas=tk.Canvas(host,bg=self.palette['bg'],highlightthickness=0,borderwidth=0,takefocus=1)
            vscroll=ttk.Scrollbar(host,orient='vertical',command=canvas.yview)
            hscroll=ttk.Scrollbar(host,orient='horizontal',command=canvas.xview)
            canvas.grid(row=0,column=0,sticky='nsew');vscroll.grid(row=0,column=1,sticky='ns');hscroll.grid(row=1,column=0,sticky='ew')
            page_host=ttk.Frame(canvas,style='Flat.Panel.TFrame')
            window=canvas.create_window(0,0,window=page_host,anchor='nw')
            self.scrollbar_targets[vscroll]=canvas;self.scrollbar_targets[hscroll]=canvas
            canvas.configure(
                yscrollcommand=lambda f,l,s=vscroll,c=canvas:self._scrollbar_for(s,c,f,l),
                xscrollcommand=lambda f,l,s=hscroll,c=canvas:self._scrollbar_for(s,c,f,l))
            for sequence,amount in (('<Prior>',-1),('<Next>',1),('<Home>',-100),('<End>',100)):
                canvas.bind(sequence,lambda e,a=amount,c=canvas:self._key_scroll_for(c,a))
            page_host.bind('<Configure>',lambda e,c=canvas,ph=page_host,w=window:self._sync_canvas_scroll(c,ph,w),add='+')
            canvas.bind('<Configure>',lambda e,c=canvas,ph=page_host,w=window:self._sync_canvas_scroll(c,ph,w),add='+')
            self._register_scroll(canvas,'y','x')
            self.shells[name]=shell;self.page_bodies[name]=body
            self.page_hosts[name]=page_host;self.page_host_windows[name]=window
            self.page_canvases[name]=canvas;self.page_vscrolls[name]=vscroll
            self.page_hscrolls[name]=hscroll

    def _footer_for(self,name):
        if name=='Пакеты':return getattr(self,'package_footer',None)
        return getattr(self,'page_footer_frames',{}).get(name)

    def _enter_shell(self,name):
        self.host_canvas=self.page_canvases[name]
        self.page_host=self.page_hosts[name]
        self.page_host_window=self.page_host_windows[name]
        self.host_scroll=self.page_vscrolls[name]
        self.host_hscroll=self.page_hscrolls[name]
        self.host=self.page_canvases[name].master
        self.body=self.page_bodies[name]
        self._page_context=name

    def _set_active_shell(self,name):
        previous=getattr(self,'_active_shell',None)
        for other,shell in self.shells.items():
            if other!=name and shell.winfo_manager():
                shell.place_forget()
        self._enter_shell(name)
        self._active_shell=self.shells[name]
        if not self._active_shell.winfo_manager():
            self._active_shell.place(x=0,y=0,relwidth=1,relheight=1)
        self._move_focus_out(previous)
        self._active_shell.lift()
        self._refresh_heading_rules()
        self._schedule_reflow()

    def _reflow_page(self,name):
        # Reflow a page without making it visible: the shell aliases are
        # temporarily pointed at that page, then restored. The current page
        # itself never changes here.
        saved=(getattr(self,'host_canvas',None),getattr(self,'page_host',None),
               getattr(self,'page_host_window',None),getattr(self,'host_scroll',None),
               getattr(self,'host_hscroll',None),getattr(self,'host',None),
               getattr(self,'body',None),getattr(self,'_page_context',None))
        self._enter_shell(name)
        try:
            canvas=self.host_canvas
            # Fits are budgeted from the viewport itself: a host requested
            # width larger than the canvas must not make an older, wider fit
            # look current on a narrower window.
            width=max(1,canvas.winfo_width())
            if width<=20:
                # The viewport is not allocated yet; record nothing, so the
                # first real Configure still runs the fits.
                return
            signature=(width,int(self.font_size.get()),self.theme.get())
            if self._fit_signature.get(name)==signature:
                return
            for context,fit in self._viewport_fits:
                if context is None or context==name:
                    try:fit()
                    except tk.TclError:pass
            self._fit_signature[name]=signature
            if name==self.current_page:
                # Fits change requested sizes; the canvas must read them
                # again after this transaction instead of keeping geometry
                # derived from the pre-fit request.
                self._layout_apply_pending=True
        finally:
            (self.host_canvas,self.page_host,self.page_host_window,self.host_scroll,
             self.host_hscroll,self.host,self.body,self._page_context)=saved

    def _reflow_active(self):
        self._reflow_page(self.current_page)

    def _scrollbar_for(self,scrollbar,canvas,first,last):
        if not self._layout_ready():
            return
        try:self.auto_scroll(scrollbar,first,last)
        except (tk.TclError,ValueError):pass

    def _sync_canvas_scroll(self,canvas,page_host,window):
        name=next((n for n,c in self.page_canvases.items() if c is canvas),None)
        if name is None:
            return
        if name!=self.current_page:
            self._layout_dirty.add(name)
            return
        self._schedule_reflow(name)

    def _apply_canvas_scroll(self,canvas,page_host,window):
        if not self._layout_ready():return
        page=next((p for p,c in self.page_canvases.items() if c is canvas),None)
        if page is None or page_host is None or window is None:return
        try:
            job=self._height_jobs.pop(canvas,None)
            if job is not None:self.root.after_cancel(job)
            if not canvas.winfo_exists() or not page_host.winfo_exists():return
            width=max(1,canvas.winfo_width(),page_host.winfo_reqwidth())
            stamp=(self._layout_epoch.get(page,0),
                   int(self.font_size.get()),self.theme.get())
            if float(canvas.itemcget(window,'width'))!=width:
                canvas.itemconfigure(window,width=width)
            height=max(1,canvas.winfo_height(),page_host.winfo_reqheight())
            region=(0,0,width,height)
            old=tuple(map(float,canvas.tk.splitlist(canvas.cget('scrollregion'))))
            if old!=region:canvas.configure(scrollregion=region)
            self._height_jobs[canvas]=self.root.after_idle(
                lambda:self._finish_canvas_scroll(
                    page,canvas,page_host,window,width,stamp,True))
        except tk.TclError:
            pass

    def _finish_canvas_scroll(self,page,canvas,host,window,width,stamp,idle):
        self._height_jobs.pop(canvas,None)
        if not self._layout_ready():return
        try:
            if not canvas.winfo_exists() or not host.winfo_exists():return
            if idle:
                self._height_jobs[canvas]=self.root.after(
                    0,lambda:self._finish_canvas_scroll(
                        page,canvas,host,window,width,stamp,False))
                return
            current=(self._layout_epoch.get(page,0),
                     int(self.font_size.get()),self.theme.get())
            target=max(1,canvas.winfo_width(),host.winfo_reqwidth())
            if current!=stamp or target!=width:
                self._schedule_reflow(page)
                return
            if host.winfo_width()!=width and canvas.winfo_ismapped():
                # An off-screen window item may keep its old allocated width
                # forever. Retry twice, then pin the geometry and let the
                # canvas Configure binding request another pass if needed.
                state=self._height_retries.get(canvas)
                retries=state[1] if state is not None and state[0]==stamp else 0
                if retries<2:
                    self._height_retries[canvas]=[stamp,retries+1]
                    self._apply_canvas_scroll(canvas,host,window)
                    return
            height=max(1,canvas.winfo_height(),host.winfo_reqheight())
            if float(canvas.itemcget(window,'height'))!=height:
                canvas.itemconfigure(window,height=height)
            region=(0,0,width,height)
            old=tuple(map(float,canvas.tk.splitlist(canvas.cget('scrollregion'))))
            if old!=region:canvas.configure(scrollregion=region)
            self._height_retries.pop(canvas,None)
            self._layout_applied[page]=(width,height,*stamp[1:])
            self._layout_dirty.discard(page)
            for bar,view in (
                (self.page_hscrolls.get(page),canvas.xview),
                (self.page_vscrolls.get(page),canvas.yview),
            ):
                if bar is not None:self._scrollbar_for(bar,canvas,*view())
            if page==self.current_page:
                # The tree now has final geometry; remeasure its static
                # heading rule instead of keeping a pre-mount fallback.
                self._refresh_heading_rules()
        except tk.TclError:
            pass

    def _key_scroll_for(self,canvas,amount):
        try:canvas.yview_scroll(amount,'units');return 'break'
        except tk.TclError:return None

    def _display_page(self,name):
        self.current_page=name
        # Apply the selected tab before the page work; the event loop paints
        # it as soon as the handler yields.
        for n,b in self.nav.items():self._set_nav_style(b,n==name)
        self._set_active_shell(name)
        self.update_log()
        self._sync_page_scroll()
        # Re-evaluate the scrollbar over a fresh page: forcing xview to the
        # start fires xscrollcommand even when the previous page left a
        # scrollbar mapped although the new page fits.
        try:self.host_canvas.xview_moveto(0)
        except tk.TclError:pass
        if name=='Журнал операций':self.update_log()
        self._schedule_reflow()
        if name=='Управление кешем':
            self.update_cache_summary()
            if self.autoload:
                # Disk inventory can be slow; show the page first and refresh
                # on the next idle turn without blocking the switch. An active
                # operation owns the status until it finishes.
                if self.busy or self.pending_confirm is not None:
                    self.cache_inventory_pending=True
                else:
                    self.set_operation_state('running','Обновление инвентаря кеша')
                    self.root.after_idle(self._refresh_cache_after_switch)
        # The activated page has real geometry now; remeasure its static
        # heading rule after the deferred layout transaction completes.
        self._schedule_heading_refresh(1)
    def _schedule_heading_refresh(self,delay='idle'):
        job=getattr(self,'_heading_refresh_job',None)
        if job is not None:
            try:self.root.after_cancel(job)
            except tk.TclError:pass
            self._heading_refresh_job=None
        try:
            if delay=='idle':
                self._heading_refresh_job=self.root.after_idle(self._run_heading_refresh)
            else:
                self._heading_refresh_job=self.root.after(delay,self._run_heading_refresh)
        except tk.TclError:
            self._heading_refresh_job=None
    def _run_heading_refresh(self):
        self._heading_refresh_job=None
        self._refresh_heading_rules()
    def _refresh_cache_after_switch(self):
        if self.current_page!='Управление кешем' or not self.autoload:return
        self.refresh_cache_inventory()
    def build_device_journal(self,parent):
        left=ttk.Frame(parent);self.left_column=left
        left.pack(fill='both',expand=True)
        device_card=self.panel(left,padding=7);device_card.pack(fill='x',pady=(0,8));self.device_card=device_card
        self.device_canvas=tk.Canvas(device_card,bg=self.palette['panel'],highlightthickness=0,borderwidth=0,height=150)
        self.device_canvas.pack(fill='both',expand=True)
        device=ttk.Frame(self.device_canvas,style='Flat.Panel.TFrame')
        item=self.device_canvas.create_window(0,0,window=device,anchor='nw')
        device.bind('<Configure>',lambda e:self.device_canvas.configure(scrollregion=self.device_canvas.bbox('all'),height=e.height))
        self.device_canvas.bind('<Configure>',lambda e:self.device_canvas.itemconfigure(item,width=e.width))
        self._register_scroll(self.device_canvas,'y')
        self.title(device,'Устройство').pack(anchor='w',pady=(2,6))
        self.device_photo=None
        identity=ttk.Frame(device,style='Flat.Panel.TFrame');identity.pack(fill='x')
        self.device_image=ttk.Label(identity,text='',style='Muted.TLabel',anchor='center')
        self.device_image.pack(side='left',padx=(0,6),pady=(0,4))
        self.device_label=ttk.Label(identity,text='iPhone не подключён',width=1,justify='left');self.device_label.pack(side='left',fill='x',expand=True,pady=(2,4))
        journal=self.panel(left,padding=7);journal.pack(fill='both',expand=True)
        self.title(journal,'Журнал событий').pack(anchor='w',pady=(0,2))
        ttk.Label(journal,text='Текущая сессия',style='Muted.TLabel').pack(anchor='w',pady=(0,4))
        area,self.live_log=self.text_area(journal);area.pack(fill='both',expand=True)
        self.live_log.configure(height=3,padx=6,pady=5)
        self.live_log.tag_configure('muted',foreground=self.palette['muted'])
        self._journal_attach(self.live_log)

    def build_packages(self):
        p=self.page('Пакеты');top=ttk.Frame(p);top.pack(fill='both',expand=True)
        sims=ttk.Frame(top);sims.pack(fill='x',pady=(0,6));self.sim_labels={};self.sim_titles={};self.sim_cards={}
        for i,slot in enumerate(SLOTS,1):
            sims.columnconfigure(i-1,weight=1,uniform='sim')
            sim=RoundedPanel(sims,self.palette,padding=6,radius=12,fill_key='field',outer_key='bg')
            sim.grid(row=0,column=i-1,sticky='nsew',padx=(0,3) if i==1 else (3,0));self.rounded_panels.append(sim);self.sim_cards[slot]=sim
            self.sim_titles[slot]=ttk.Label(sim,text=f'SIM {i}',style='SimTitle.TLabel',width=1);self.sim_titles[slot].pack(fill='x')
            self.sim_labels[slot]=ttk.Label(sim,text='Нет данных',style='Sim.TLabel',width=1,justify='left');self.sim_labels[slot].pack(fill='x',pady=(1,0))
            sim.bind('<Configure>',lambda e,sl=slot:self._fit_sim(sl,e.width),add='+')
        table=self.panel(top);table.pack(fill='both',expand=True)
        header=ttk.Frame(table,style='Flat.Panel.TFrame');header.pack(fill='x');self.page_title(header,'Каталог операторских пакетов').pack(side='left')
        filters=ttk.Frame(table,style='Flat.Panel.TFrame');filters.pack(fill='x',pady=(7,4))
        self.query=tk.StringVar(master=self.root);self.filter_mode=tk.StringVar(master=self.root,value='Рекомендации');self.filter_slot=tk.StringVar(master=self.root,value='SIM 1')
        search_label=ttk.Label(filters,text='Поиск пакетов',style='Muted.TLabel')
        search_entry=ttk.Entry(filters,textvariable=self.query,width=12)
        search_clear=self.btn(filters,'Очистить',lambda:self.query.set(''))
        filters.columnconfigure(1,weight=1)
        search_layout={'mode':None}
        def fit_search(event=None):
            width=self.fit_width(event,filters,'Пакеты',32)
            need=(search_label.winfo_reqwidth()+search_entry.winfo_reqwidth()
                  +search_clear.winfo_reqwidth()+20)
            if width<need:
                if search_entry.winfo_reqwidth()+search_clear.winfo_reqwidth()+12>width:
                    mode='stack3'
                else:
                    mode='stack2'
            else:
                mode='row'
            if search_layout['mode']==mode:return
            search_layout['mode']=mode
            if mode=='stack3':
                search_label.grid(row=0,column=0,columnspan=1,sticky='w',padx=0,pady=(0,4))
                search_entry.grid(row=1,column=0,columnspan=2,sticky='ew',padx=0,pady=0)
                search_clear.grid(row=2,column=0,columnspan=2,sticky='w',padx=0,pady=(3,0))
            elif mode=='stack2':
                search_label.grid(row=0,column=0,columnspan=1,sticky='w',padx=0,pady=(0,4))
                search_entry.grid(row=1,column=0,columnspan=1,sticky='ew',padx=(0,6),pady=0)
                search_clear.grid(row=1,column=1,columnspan=1,sticky='e',padx=0,pady=0)
            else:
                search_label.grid(row=0,column=0,columnspan=1,sticky='w',padx=(0,8),pady=0)
                search_entry.grid(row=0,column=1,columnspan=1,sticky='ew',padx=(0,5),pady=0)
                search_clear.grid(row=0,column=2,columnspan=1,sticky='e',padx=0,pady=0)
        filters.bind('<Configure>',fit_search,add='+');self._on_viewport(fit_search)
        fit_search()
        filters2=ttk.Frame(table,style='Flat.Panel.TFrame');filters2.pack(fill='x',pady=(0,5))
        mode_frame=ttk.Frame(filters2,style='Flat.Panel.TFrame')
        slot_frame=ttk.Frame(filters2,style='Flat.Panel.TFrame')
        self.mode_buttons=self.choice_buttons(mode_frame,self.filter_mode,(('Рекомендации','Рекомендуемые'),('Все пакеты','Все профили')))
        self.slot_buttons=self.choice_buttons(slot_frame,self.filter_slot,(('SIM 1','SIM 1'),('SIM 2','SIM 2')))
        mode_frame.grid(row=0,column=0,sticky='w')
        slot_frame.grid(row=0,column=1,sticky='w',padx=(8,0))
        def fit_filters(event=None):
            width=self.fit_width(event,filters2,'Пакеты',32)
            if width<=20:return
            mode_w=self.fit_choice_row(mode_frame,self.mode_buttons,width)
            slot_w=self.fit_choice_row(slot_frame,self.slot_buttons,width)
            needed=mode_w+slot_w+8
            info=slot_frame.grid_info()
            if width<needed:
                if int(info.get('row',0))!=1:slot_frame.grid_configure(row=1,column=0,sticky='ew',padx=0,pady=(4,0))
            elif int(info.get('row',0))!=0:
                slot_frame.grid_configure(row=0,column=1,sticky='w',padx=(8,0),pady=0)
        filters2.bind('<Configure>',fit_filters,add='+');self._on_viewport(fit_filters);fit_filters()
        for v in (self.query,self.filter_mode,self.filter_slot):self.watch(v,lambda *a:self.render_rows())
        wrap=RoundedPanel(table,self.palette,padding=7,radius=12,
                          fill_key='field',outer_key='panel')
        self.rounded_panels.append(wrap);wrap.pack(fill='both',expand=True)
        self.catalog_viewport=wrap
        wrap.grid_propagate(False);self._fit_catalog_viewport()
        columns=('name','region','identifier','version','cache')
        self.tree=ttk.Treeview(wrap,columns=columns,displaycolumns=('identifier','region','version'),style='Catalog.Treeview',show='tree headings',selectmode='browse',height=4)
        self.tree.column('#0',width=34,minwidth=34,stretch=False);self.tree.heading('#0',text='')
        self.star_image=self._star_for_theme()
        for c,h,w in zip(columns,('Оператор / пакет','Регион','Пакет','Версия','Кеш'),(180,65,135,70,110)):
            self.tree.heading(c,text=h,anchor='w');self.tree.column(c,width=w,minwidth=w,stretch=False,anchor='w')
        sb=ttk.Scrollbar(wrap,command=self.tree.yview);self.tree.configure(yscrollcommand=lambda a,b:self.auto_scroll(sb,a,b));self.tree.grid(row=0,column=0,sticky='nsew');sb.grid(row=0,column=1,sticky='ns');wrap.rowconfigure(0,weight=1);wrap.columnconfigure(0,weight=1);hs=ttk.Scrollbar(wrap,orient='horizontal',command=self.tree.xview);self.tree.configure(xscrollcommand=lambda a,b:self.auto_scroll(hs,a,b));hs.grid(row=1,column=0,sticky='ew')
        self.scrollbar_targets[sb]=self.tree;self.scrollbar_targets[hs]=self.tree
        self._register_scroll(self.tree,'y','x')
        self.tree.bind('<Configure>',self.resize_columns,add='+');self._on_viewport(lambda:self.resize_columns(type('Width',(),{'width':self.tree.winfo_width()})()));self.tree.bind('<Double-1>',lambda e:self.assign_current());self.tree.bind('<<TreeviewSelect>>',lambda e:self.show_row_note())
        self._heading_rule(wrap,self.tree)
        self.table_summary=ttk.Label(table,text='Нет данных каталога',style='Muted.TLabel');self.table_summary.pack(fill='x',pady=(5,0),side='bottom',before=wrap)
        # A wrapped label must not request the width of its previous viewport:
        # otherwise resizing smaller makes the entire page retain that width.
        note=ttk.Frame(table,style='Flat.Panel.TFrame');note.pack(fill='x',side='bottom',before=self.table_summary,pady=(2,0))
        note.columnconfigure(0,weight=1);note.rowconfigure(0,weight=1)
        self.note_canvas=tk.Canvas(note,bg=self.palette['panel'],highlightthickness=0,borderwidth=0,height=2*nametofont('TkDefaultFont',root=self.root).metrics('linespace')+4,width=160)
        self.note_canvas.grid(row=0,column=0,sticky='nsew')
        sb_note=ttk.Scrollbar(note,orient='vertical',command=self.note_canvas.yview);sb_note.grid(row=0,column=1,sticky='ns')
        self.note_canvas.configure(yscrollcommand=lambda a,b:self.auto_scroll(sb_note,a,b))
        self._register_scroll(self.note_canvas,'y');self.scrollbar_targets[sb_note]=self.note_canvas
        # The note is a two-line viewport; keyboard users must be able to
        # reach the hidden part without a pointing device.
        self.note_canvas.configure(takefocus=1,yscrollincrement=max(1,nametofont('TkDefaultFont',root=self.root).metrics('linespace')))
        self.note_canvas.bind('<Up>',lambda e:self.note_canvas.yview_scroll(-1,'units'))
        self.note_canvas.bind('<Down>',lambda e:self.note_canvas.yview_scroll(1,'units'))
        self.note_canvas.bind('<Prior>',lambda e:self.note_canvas.yview_scroll(-1,'pages'))
        self.note_canvas.bind('<Next>',lambda e:self.note_canvas.yview_scroll(1,'pages'))
        self.note_canvas.bind('<Home>',lambda e:self.note_canvas.yview_moveto(0))
        self.note_canvas.bind('<End>',lambda e:self.note_canvas.yview_moveto(1))
        self.row_note=ttk.Label(self.note_canvas,text='',width=1,wraplength=160,justify='left',style='Muted.TLabel')
        note_item=self.note_canvas.create_window(0,0,anchor='nw',window=self.row_note)
        def fit_note(event):
            width=max(1,event.width);self.note_canvas.itemconfigure(note_item,width=width)
            # Keep wrap width stable when the inner scrollbar appears.
            self.row_note.configure(wraplength=max(1,width-sb_note.winfo_reqwidth()))
        self.note_canvas.bind('<Configure>',fit_note,add='+')
        self.row_note.bind('<Configure>',lambda e:self.note_canvas.configure(scrollregion=self.note_canvas.bbox('all')),add='+')
        self.assign_button=self.btn(table,'Выбрать пакет для SIM 1',self.assign_current,primary=True,guard=True);self.assign_button.pack(anchor='e',pady=(4,0),side='bottom',before=note)
        font=nametofont('TkDefaultFont',root=self.root)
        def fit_assign(event=None):
            width=self.fit_width(event,table,'Пакеты',20)
            if width<=20:return
            base='Выбрать пакет для '+self.filter_slot.get()
            label=self.wrapped_label(base,max(60,width-18),font)
            if str(self.assign_button.cget('text'))!=label:
                self.assign_button.configure(text=label)
        table.bind('<Configure>',fit_assign,add='+');self._on_viewport(fit_assign);fit_assign()
        self._fit_assign=fit_assign
        controls=self.panel(self.package_footer,padding=8);controls.pack(fill='x')
        head=ttk.Frame(controls,style='Flat.Panel.TFrame');head.pack(fill='x')
        self.title(head,'План установки').pack(side='left')
        self.bind_button=self.btn(head,'Привязать выбранные пакеты',self.bind_packages,primary=True)
        self.bind_button.pack(side='right')
        def fit_footer_head(event=None):
            width=self.fit_width(event,head,'Пакеты',20)
            if width<=20:return
            label=self.wrapped_label('Привязать выбранные пакеты',max(60,width-60),font)
            if str(self.bind_button.cget('text'))!=label:
                self.bind_button.configure(text=label)
        head.bind('<Configure>',fit_footer_head,add='+');self._on_viewport(fit_footer_head);fit_footer_head()
        line=ttk.Frame(controls,style='Flat.Panel.TFrame');line.pack(fill='x',pady=(5,0))
        self.plan_vars={};self.plan_boxes={}
        for i,slot in enumerate(SLOTS,1):
            f=ttk.Frame(line,style='Flat.Panel.TFrame');f.pack(side='left',fill='x',expand=True,
                                                            padx=(0,8) if i==1 else (8,0))
            ttk.Label(f,text=f'SIM {i}',style='Muted.TLabel').pack(side='left',padx=(0,5))
            v=tk.StringVar(master=self.root,value=UNCHANGED);self.plan_vars[slot]=v
            w=ttk.Combobox(f,textvariable=v,values=[UNCHANGED],state='disabled',width=18)
            w.pack(side='left',fill='x',expand=True);self.plan_boxes[slot]=w
            self.watch(v,lambda *a:self.update_controls())
        self.footer=controls
        self.footer_buttons=[]
        secondary=ttk.Frame(controls,style='Flat.Panel.TFrame');secondary.pack(fill='x',pady=(5,0))
        self.footer_buttons.append(self.btn(secondary,'Скачать все пакеты…',lambda:self.show_page('Загрузка пакетов')))
        self.update_bindings_button=self.btn(secondary,'Обновить привязки…',self.update_bindings,guard=True);self.footer_buttons.append(self.update_bindings_button)
        self.rollback_bindings_button=self.btn(secondary,'Откатить обновление…',self.rollback_bindings,guard=True);self.footer_buttons.append(self.rollback_bindings_button)
        for index,button in enumerate(self.footer_buttons):
            button.grid(row=0,column=index,sticky='ew',padx=(0 if index==0 else 8,0))
            secondary.columnconfigure(index,weight=1,uniform='plan-actions')

    def auto_scroll(self,widget,first,last):
        widget.set(first,last)
        first,last=float(first),float(last)
        if 0.0<=first<last<=1.0:
            self._request_scrollbar(widget,last-first<1.0)

    def _request_scrollbar(self,widget,visible):
        # Mapping a scrollbar from inside its own scroll command resizes the
        # widget that issued the command and can make Tk 8.6 X11 alternate
        # show/hide forever in the same geometry cycle. Apply the decision in
        # the next event-loop turn instead.
        if widget is None:return
        self._scrollbar_visibility[widget]=visible
        if widget in self._scrollbar_jobs:return
        try:
            self._scrollbar_jobs[widget]=self.root.after(
                0,lambda w=widget:self._flush_scrollbar(w))
        except tk.TclError:pass

    def _request_panel(self,panel):
        if getattr(self,'_closing',False) or getattr(self,'_destroyed',False):
            return
        self._panel_dirty.add(panel)
        self._arm_panels()

    def _arm_panels(self):
        if self._panel_job is None:
            try:self._panel_job=self.root.after_idle(self._panel_idle)
            except tk.TclError:pass

    def _panel_idle(self):
        # One idle-to-timer barrier lets the whole layout transaction finish
        # before any panel is rasterised at its final size.
        self._panel_job=self.root.after(0,self._flush_panels)

    def _flush_panels(self):
        self._panel_job=None
        if getattr(self,'_closing',False) or getattr(self,'_destroyed',False):
            self._panel_dirty.clear()
            return
        busy=(getattr(self,'_building',False) or self._page_scroll_running
              or any(getattr(self,name,None) is not None for name in (
                  '_page_scroll_job','_page_scroll_correction',
                  '_all_pages_job','_all_pages_correction'))
              or self._height_jobs or self._scrollbar_jobs
              or self._scrollbar_visibility)
        if busy:
            self._arm_panels()
            return
        panels=tuple(self._panel_dirty)
        self._panel_dirty.clear()
        for panel in panels:
            panel._draw_pending=False
            try:
                if panel.winfo_exists() and panel.winfo_ismapped():
                    panel._draw(settled=True)
            except tk.TclError:
                pass

    def _flush_scrollbar(self,widget):
        self._scrollbar_jobs.pop(widget,None)
        visible=self._scrollbar_visibility.pop(widget,None)
        if visible is None or not self._layout_ready():
            return
        try:
            if not widget.winfo_exists():
                return
            slot=getattr(widget,'_cs_slot',None)
            if slot is None:
                widget.grid()
                info=widget.grid_info()
                slot=ttk.Frame(widget.master,style='Flat.Panel.TFrame')
                slot.grid(row=int(info.get('row',0)),column=int(info.get('column',0)),
                          rowspan=int(info.get('rowspan',1)),
                          columnspan=int(info.get('columnspan',1)),
                          sticky=str(info.get('sticky','')))
                slot.lower(widget)
                widget._cs_slot=slot
            slot.configure(width=widget.winfo_reqwidth(),
                           height=widget.winfo_reqheight())
            if visible:
                if not widget.winfo_manager():widget.grid()
            elif widget.winfo_manager():widget.grid_remove()
        except tk.TclError:
            pass

    def resize_columns(self,event):
        if event.width<50:return
        font=nametofont('TkDefaultFont',root=self.root)
        scale=max(1.0,self.font_size.get()/11)
        columns=('identifier','region','version')
        keys=('identifier','country','version')
        floors=(155,72,65)
        widths=[]
        for column,key,floor in zip(columns,keys,floors):
            heading=self.tree.heading(column,'text')
            needed=max([font.measure(str(heading))]+[font.measure(str(row.get(key,''))) for row in self.rowmap.values()])+24*scale
            # The floors absorb short values, not the font ratio: scaling the
            # floor by the full font multiplier asks for more width than the
            # table has and forces an avoidable horizontal scrollbar.
            widths.append(max(floor+30*(scale-1), min(440*scale,needed)))
        available=event.width-int(self.tree.column('#0','width'));extra=max(0,available-sum(widths)-4)
        # Keep measured content widths, then share remaining space across
        # all visible columns rather than stretching only the identifier.
        weights=(0.45,0.34,0.21)
        fitted=[int(width+extra*weight) for width,weight in zip(widths,weights)]
        if extra>0:fitted[-1]+=max(0,int(available)-4-sum(fitted))
        for column,value in zip(columns,fitted):
            self.tree.column(column,width=value,minwidth=value)

    def build_action(self,name):
        p=self.page(name);f=self.panel(p);f.pack(fill='both',expand=True);self.page_title(f,'Сброс привязок').pack(anchor='w')
        text='Штатное удаление привязок выбранных SIM. Это не сброс iPhone и не удаление данных.'
        intro=ttk.Label(f,text=text,wraplength=550);self._adaptive_wrap(intro,f,source=self.host_canvas);intro.pack(anchor='w',pady=6)
        opts={s:tk.BooleanVar(master=self.root,value=False) for s in SLOTS};checks={};self.reset_labels={};self.reset_cards={}
        hint=ttk.Label(f,text='Нажмите на карточки SIM, привязки которых нужно сбросить.',style='Muted.TLabel',wraplength=550);self._adaptive_wrap(hint,f,source=self.host_canvas);hint.pack(anchor='w')
        for i,s in enumerate(SLOTS,1):
            card=RoundedPanel(f,self.palette,padding=8,radius=12,fill_key='field',outer_key='panel');card.pack(fill='x',pady=4);self.rounded_panels.append(card);self.reset_cards[s]=card
            checks[s]=ttk.Button(card,text=f'SIM {i}',command=lambda slot=s:opts[slot].set(not opts[slot].get()),state='disabled',style='Field.TButton');checks[s].pack(fill='x',pady=(0,4));self.watch(opts[s],lambda *a:self.update_controls())
            self.reset_labels[s]=ttk.Label(card,text='Нет актуальных данных',justify='left',wraplength=550,style='Reset.TLabel');self._adaptive_wrap(self.reset_labels[s],card,pad=60,source=self.host_canvas);self.reset_labels[s].pack(anchor='w',fill='x')
            # Card and label clicks use the same guarded native action as the checkbox.
            for widget in (card,card.canvas,self.reset_labels[s]):widget.bind('<Button-1>',lambda event,slot=s:self.toggle_reset_card(slot))
        after=ttk.Label(f,text='После сброса потребуется одна перезагрузка iPhone. Результат проверяется по журналу iOS.',style='Muted.TLabel',wraplength=550);self._adaptive_wrap(after,f,source=self.host_canvas);after.pack(anchor='w',pady=(6,0))
        footer=self.panel(self.page_footer_frames[name],padding=7);footer.pack(fill='x')
        button=self.btn(footer,'Сбросить выбранные привязки',lambda n=name:self.run_action(n),primary=True);button.pack(side='right')
        if not hasattr(self,'actions'):self.actions={}
        self.actions[name]=(opts,checks,button)
    def build_download(self):
        p=self.page('Загрузка пакетов');f=self.panel(p);f.pack(fill='both',expand=True);self.page_title(f,'Загрузка пакетов').pack(anchor='w')
        desc=ttk.Label(f,text='Загружаются только оригинальные пакеты Apple. Телефон не изменяется. Выберите точную модель, плату и сборку; полный IPSW не скачивается.',wraplength=550);self._adaptive_wrap(desc,f,source=self.host_canvas);desc.pack(anchor='w',pady=6)
        grid=ttk.Frame(f,style='Flat.Panel.TFrame');grid.pack(fill='x',pady=3);grid.columnconfigure(1,weight=1)
        self.model_var=tk.StringVar(master=self.root);self.board_var=tk.StringVar(master=self.root);self.firmware_var=tk.StringVar(master=self.root)
        self.models={m:b for m,b in self.engine.device_models()};self.firmware_map={}
        pairs=[]
        for i,(label,var,width) in enumerate((('Модель (ProductType)',self.model_var,20),
                                              ('Аппаратная плата',self.board_var,20),
                                              ('Версия iOS и сборка',self.firmware_var,20))):
            tag=ttk.Label(grid,text=label);tag.grid(row=i,column=0,sticky='w',padx=4,pady=5)
            if i==0:
                field=ttk.Combobox(grid,textvariable=var,values=list(self.models),width=width,state='readonly')
                self.model_combo=field
            elif i==1:
                field=ttk.Entry(grid,textvariable=var,width=width,state='readonly');self.board_combo=field
            else:
                field=ttk.Combobox(grid,textvariable=var,width=width,state='readonly')
                self.firmware_combo=field
            field.grid(row=i,column=1,sticky='ew',padx=4,pady=5)
            pairs.append((tag,field))
        fields_layout={'stacked':None}
        def fit_fields(event=None):
            # A long caption plus a 20-character field cannot share one row on
            # a narrow page; stack the field under its caption instead of
            # forcing the whole page into horizontal scrolling.
            width=self.page_canvases['Загрузка пакетов'].winfo_width()-32
            stacked=any(tag.winfo_reqwidth()+field.winfo_reqwidth()+16>width for tag,field in pairs)
            if fields_layout['stacked']==stacked:return
            fields_layout['stacked']=stacked
            for i,(tag,field) in enumerate(pairs):
                if stacked:
                    tag.grid_configure(row=2*i,column=0,columnspan=2,sticky='w',padx=4,pady=(5,0))
                    field.grid_configure(row=2*i+1,column=0,columnspan=2,sticky='ew',padx=4,pady=(0,5))
                else:
                    tag.grid_configure(row=i,column=0,columnspan=1,sticky='w',padx=4,pady=5)
                    field.grid_configure(row=i,column=1,columnspan=1,sticky='ew',padx=4,pady=5)
        grid.bind('<Configure>',fit_fields,add='+');self._on_viewport(fit_fields)
        fit_fields()
        self.watch(self.model_var,self.model_changed);self.watch(self.firmware_var,self.firmware_changed)
        buttons=ttk.Frame(f,style='Flat.Panel.TFrame');buttons.pack(fill='x',pady=10)
        list_button=self.btn(buttons,'Получить список iOS',self.load_firmwares,guard=True)
        current_button=self.btn(buttons,'Текущий iPhone',self.use_current_device,guard=True)
        list_button.grid(row=0,column=0,sticky='w',padx=(0,5))
        current_button.grid(row=0,column=1,sticky='w',padx=0)
        def fit_buttons(event=None):
            width=self.page_canvases['Загрузка пакетов'].winfo_width()-32
            need=list_button.winfo_reqwidth()+current_button.winfo_reqwidth()+16
            info=current_button.grid_info()
            if width<need:
                if int(info.get('row',0))!=1:
                    current_button.grid_configure(row=1,column=0,sticky='w',padx=0,pady=(6,0))
            elif int(info.get('row',0))!=0:
                current_button.grid_configure(row=0,column=1,sticky='w',padx=0,pady=0)
        buttons.bind('<Configure>',fit_buttons,add='+');self._on_viewport(fit_buttons);fit_buttons()
        self.btn(f,'Проверить кеш прошивки',self.check_target_cache,guard=True).pack(anchor='w',pady=(4,0))
        self.target_cache_text=tk.StringVar(master=self.root,value='Кеш выбранной прошивки не проверен')
        counts=ttk.Frame(f,style='Flat.Panel.TFrame');counts.pack(fill='x',pady=(5,2))
        self.target_counts={};count_cards=[]
        for i,(key,label) in enumerate((('total','Всего пакетов'),('cached','Проверено'),('missing','Не загружено'),('errors','Ошибки'))):
            card=RoundedPanel(counts,self.palette,padding=8,radius=12,fill_key='field',outer_key='panel');card.grid(row=0,column=i,sticky='nsew',padx=2);self.rounded_panels.append(card);count_cards.append(card)
            value=tk.StringVar(master=self.root,value='—');self.target_counts[key]=value
            ttk.Label(card,textvariable=value,style='Reset.TLabel',font='TkHeadingFont').pack(anchor='center')
            ttk.Label(card,text=label,style='Reset.TLabel',wraplength=150,justify='center').pack(anchor='center')
        self.count_cards=count_cards
        counts_layout={'columns':None}
        def fit_counts(event=None):
            # Equal grid cells include each card's 4 px horizontal padding;
            # the outer page panel consumes its real padding on both sides.
            width=max(1,self.page_canvases['Загрузка пакетов'].winfo_width()
                      -2*f._padding)
            cell=max(card.winfo_reqwidth()+4 for card in count_cards)
            columns=next((n for n in (4,2,1) if n*cell<=width),1)
            if counts_layout['columns']==columns:return
            counts_layout['columns']=columns
            for column in range(4):counts.columnconfigure(column,weight=0,uniform='')
            for column in range(columns):counts.columnconfigure(column,weight=1,uniform='counts')
            for index,card in enumerate(count_cards):
                row,column=divmod(index,columns)
                card.grid_configure(row=row,column=column,sticky='nsew',padx=2,pady=2)
        counts.bind('<Configure>',fit_counts,add='+');self._on_viewport(fit_counts);fit_counts()
        target=ttk.Label(f,textvariable=self.target_cache_text,wraplength=550);self._adaptive_wrap(target,f,source=self.host_canvas);target.pack(anchor='w',pady=4)
        # Two 32 px rows plus the approved 2 px gap fit the 90 px budget.
        footer=RoundedPanel(self.page_footer_frames['Загрузка пакетов'],
                            self.palette,padding=12)
        self.rounded_panels.append(footer);footer.pack(fill='x')
        row=ttk.Frame(footer,style='Flat.Panel.TFrame');row.pack(fill='x')
        row.columnconfigure(0,weight=1)
        self.download_button=self.btn(row,'Скачать все пакеты',self.download,primary=True)
        self.download_button.grid(row=0,column=3,sticky='e')
        self.cancel_button=self.btn(row,'Отменить после текущего пакета',self.cancel_download)
        self.cancel_button.grid(row=0,column=2,sticky='e',padx=(6,0))
        # The slot stays reserved so a later progress bar can never take space
        # from the status text; it only widens while downloading.
        self.progress_slot=ttk.Frame(row,style='Flat.Panel.TFrame',width=1,height=28);self.progress_slot.grid(row=0,column=1,sticky='e',padx=(8,0));self.progress_slot.grid_propagate(False)
        self.progress=ttk.Progressbar(self.progress_slot,mode='determinate',length=144)
        self.progress_display=tk.StringVar(master=self.root,value=str(self.progress_text.get()))
        linespace=nametofont('TkDefaultFont',root=self.root).metrics('linespace')
        self.progress_holder=ttk.Frame(row,style='Flat.Panel.TFrame',width=120,height=linespace+6)
        self.progress_holder.grid_propagate(False)
        self.progress_holder.pack_propagate(False)
        progress_label=ttk.Label(self.progress_holder,textvariable=self.progress_display,justify='left')
        self.progress_label=progress_label
        progress_label.pack(fill='both',expand=True)
        def fit_progress(event=None):
            try:
                width=(self.page_canvases['Загрузка пакетов'].winfo_width()
                       -2*footer._padding)
                if width<50:return
                font=nametofont('TkDefaultFont',root=self.root)
                def inset_req(button,text):
                    current=str(button.cget('text'))
                    current_width=max((font.measure(line)
                                       for line in current.splitlines()),default=0)
                    insets=max(0,button.winfo_reqwidth()-current_width)
                    if insets+font.measure(text)>width:
                        label=self.wrapped_label(text,width,font,inset=insets)
                        if str(button.cget('text'))!=label:
                            button.configure(text=label)
                        current_width=max((font.measure(line)
                                           for line in label.splitlines()),default=0)
                        return insets+current_width
                    return insets+font.measure(text)
                for button,text in (
                        (self.download_button,'Скачать все пакеты'),
                        (self.cancel_button,'Отменить после текущего пакета')):
                    button.configure(width=0)
                    if str(button.cget('text'))!=text:button.configure(text=text)
                def raw_req(button,text):
                    current=str(button.cget('text'))
                    current_width=max((font.measure(line)
                                       for line in current.splitlines()),default=0)
                    insets=max(0,button.winfo_reqwidth()-current_width)
                    return insets+font.measure(text),insets
                start_raw,start_inset=raw_req(self.download_button,'Скачать все пакеты')
                cancel_raw,cancel_inset=raw_req(
                    self.cancel_button,'Отменить после текущего пакета')
                slot=int(self.progress_slot.cget('width'))
                def wrap_to(button,text,budget,inset):
                    if inset+font.measure(text)<=budget:
                        if str(button.cget('text'))!=text:button.configure(text=text)
                        return inset+font.measure(text)
                    label=self.wrapped_label(text,budget,font,inset=inset)
                    if str(button.cget('text'))!=label:button.configure(text=label)
                    return inset+max((font.measure(line)
                                      for line in label.splitlines()),default=0)
                if slot+cancel_raw+start_raw+14<=width:
                    mode='row'
                    cancel=wrap_to(self.cancel_button,'Отменить после текущего пакета',width,cancel_inset)
                    start=wrap_to(self.download_button,'Скачать все пакеты',width,start_inset)
                elif slot+start_raw+8<=width:
                    mode='download_slot_row0'
                    cancel=wrap_to(self.cancel_button,'Отменить после текущего пакета',width,cancel_inset)
                    start=wrap_to(self.download_button,'Скачать все пакеты',width,start_inset)
                elif slot+cancel_raw+8<=width:
                    mode='slot_cancel_row1'
                    cancel=wrap_to(self.cancel_button,'Отменить после текущего пакета',
                                   max(60,width-slot-8),cancel_inset)
                    start=wrap_to(self.download_button,'Скачать все пакеты',width,start_inset)
                else:
                    mode='three_rows'
                    cancel=wrap_to(self.cancel_button,'Отменить после текущего пакета',width,cancel_inset)
                    start=wrap_to(self.download_button,'Скачать все пакеты',width,start_inset)
                text=self._measure_text(str(self.progress_text.get()),width)
                def norm(value):
                    if isinstance(value,(tuple,list)):
                        return tuple(str(v) for v in value)
                    return (str(value),str(value))
                def place(widget,**kw):
                    info=widget.grid_info()
                    same=(int(info.get('row',0)),int(info.get('column',0)),
                          int(info.get('columnspan',1)),str(info.get('sticky','')),
                          norm(info.get('padx',0)),norm(info.get('pady',0)))
                    want=(kw.get('row',0),kw.get('column',0),kw.get('columnspan',1),
                          kw.get('sticky','') or str(info.get('sticky','')),
                          norm(kw.get('padx',0)),norm(kw.get('pady',0)))
                    if same!=want:widget.grid_configure(**kw)
                def set_wrap(value):
                    value=int(value)
                    allocated=progress_label.winfo_width()
                    if allocated>1:value=max(1,min(value,allocated))
                    if int(float(progress_label.cget('wraplength') or 0))!=value:
                        progress_label.configure(wraplength=value)
                if mode=='row':
                    place(self.progress_slot,row=0,column=1,columnspan=1,sticky='e',padx=(8,0),pady=0)
                    place(self.cancel_button,row=0,column=2,columnspan=1,sticky='e',padx=(6,0),pady=0)
                    place(self.download_button,row=0,column=3,columnspan=1,sticky='e',padx=0,pady=0)
                    budget=max(120,width-(slot+cancel+start+14))
                    place(self.progress_holder,row=0,column=0,columnspan=1,sticky='ew',padx=0,pady=0)
                    set_wrap(budget)
                elif mode=='download_slot_row0':
                    place(self.progress_slot,row=0,column=0,columnspan=1,sticky='w',padx=0,pady=0)
                    place(self.download_button,row=0,column=3,columnspan=1,sticky='e',padx=0,pady=0)
                    place(self.cancel_button,row=1,column=0,columnspan=4,sticky='e',padx=0,pady=(2,0))
                    budget=max(120,width-(slot+start+16))
                    place(self.progress_holder,row=0,column=1,columnspan=2,sticky='ew',padx=(8,8),pady=0)
                    set_wrap(budget)
                elif mode=='slot_cancel_row1':
                    place(self.download_button,row=0,column=3,columnspan=1,sticky='e',padx=0,pady=0)
                    place(self.progress_slot,row=1,column=0,columnspan=1,sticky='w',padx=0,pady=(2,0))
                    place(self.cancel_button,row=1,column=1,columnspan=3,sticky='e',padx=(8,0),pady=(2,0))
                    budget=max(120,width-start-16)
                    place(self.progress_holder,row=0,column=0,columnspan=3,sticky='ew',padx=(0,8),pady=0)
                    set_wrap(budget)
                else:
                    place(self.download_button,row=0,column=3,columnspan=1,sticky='e',padx=0,pady=0)
                    place(self.progress_slot,row=1,column=0,columnspan=1,sticky='w',padx=0,pady=(2,0))
                    place(self.cancel_button,row=2,column=0,columnspan=4,sticky='e',padx=0,pady=(2,0))
                    budget=max(120,width-start-16)
                    place(self.progress_holder,row=0,column=0,columnspan=3,sticky='ew',padx=(0,8),pady=0)
                    set_wrap(budget)
                # The slot holds no text when idle; keep its width bounded by
                # the space the current mode leaves.
                try:self.progress_slot.configure(width=max(1,min(slot,width)))
                except tk.TclError:pass
                # A long status must never grow the pinned panel without a
                # bound on Tk 9.0.4. Show at most two wrapped lines here; the
                # full text remains in the status bar and the journal.
                wrap=int(float(progress_label.cget('wraplength') or 0))
                if wrap>0:
                    font=nametofont('TkDefaultFont',root=self.root)
                    remaining=' '.join(str(self.progress_text.get()).split())
                    lines=[]
                    def fits(text,limit):
                        return self._measure_text(text,limit)<=limit
                    for index in range(2):
                        if fits(remaining,wrap):
                            lines.append(remaining);remaining='';break
                        suffix='…' if index==1 else ''
                        limit=max(1,wrap-font.measure(suffix))
                        lo,hi=0,len(remaining)
                        while lo<hi:
                            mid=(lo+hi+1)//2
                            if self._measure_text(remaining[:mid])<=limit:lo=mid
                            else:hi=mid-1
                        end=lo;boundary=remaining.rfind(' ',0,end+1)
                        if boundary>0:end=boundary
                        lines.append(remaining[:end].rstrip()+suffix)
                        remaining=remaining[end:].lstrip()
                    shown='\n'.join(lines)
                    if str(self.progress_display.get())!=shown:self.progress_display.set(shown)
                    wanted=max(1,progress_label.winfo_reqheight())
                    if int(self.progress_holder.cget('height'))!=wanted:
                        self.progress_holder.configure(height=wanted)
            except tk.TclError:
                pass
        self._fit_progress=fit_progress
        self._on_viewport(fit_progress)
        progress_label.bind('<Configure>',fit_progress,add='+')
        def progress_changed(*_args):
            fit_progress()
        self._progress_trace=self.progress_text.trace_add('write',progress_changed)
        row.bind('<Configure>',fit_progress,add='+')
        fit_progress()
        self.controls.extend((self.model_combo,self.board_combo,self.firmware_combo))
    def build_cache(self):
        p=self.page('Управление кешем');f=self.panel(p);f.pack(fill='both',expand=True)
        self.page_title(f,'Кеш операторских пакетов').pack(anchor='w')
        desc=ttk.Label(f,text='Все сохранённые модели и сборки iOS, независимо от подключения iPhone. Наличие файлов не заменяет проверку подписей.',wraplength=550);self._adaptive_wrap(desc,f,pad=36,source=self.host_canvas);desc.pack(anchor='w',pady=(8,8))
        tools=ttk.Frame(f,style='Flat.Panel.TFrame');tools.pack(fill='x',pady=(0,6))
        refresh_button=self.btn(tools,'Обновить список',self.refresh_cache_inventory,guard=True)
        from carrier_cdn.paths import cache_root
        folder_button=self.btn(tools,'Открыть папку кеша',lambda:open_folder(cache_root()))
        refresh_button.grid(row=0,column=0,sticky='w',padx=0)
        folder_button.grid(row=0,column=1,sticky='w',padx=(8,0))
        def fit_cache_tools(event=None):
            width=self.page_canvases['Управление кешем'].winfo_width()-32
            need=refresh_button.winfo_reqwidth()+folder_button.winfo_reqwidth()+16
            info=folder_button.grid_info()
            if width<need:
                if int(info.get('row',0))!=1:
                    folder_button.grid_configure(row=1,column=0,sticky='w',padx=0,pady=(4,0))
            elif int(info.get('row',0))!=0:
                folder_button.grid_configure(row=0,column=1,sticky='w',padx=(8,0),pady=0)
        tools.bind('<Configure>',fit_cache_tools,add='+');self._on_viewport(fit_cache_tools);fit_cache_tools()
        footer=self.panel(self.page_footer_frames['Управление кешем'],padding=7);footer.pack(fill='x')
        delete_tools=ttk.Frame(footer,style='Flat.Panel.TFrame');delete_tools.pack(fill='x')
        delete_tools.columnconfigure(1,weight=1)
        self.delete_cache_button=self.btn(delete_tools,'Удалить выбранный комплект',self.delete_selected_cache);self.delete_cache_button.grid(row=0,column=0,sticky='w');self.delete_cache_button.configure(state='disabled')
        self.clear_cache_button=self.btn(delete_tools,'Очистить весь кеш',self.clear_cache,guard=True);self.clear_cache_button.grid(row=0,column=2,sticky='e')
        tip=ttk.Label(delete_tools,text='Выберите ровно одну строку',style='Muted.TLabel')
        self._cache_tip=tip
        def fit_cache_tip(event=None):
            if not delete_tools.winfo_exists():return
            width=delete_tools.winfo_width()
            if width<50:return
            need=self.delete_cache_button.winfo_reqwidth()+self.clear_cache_button.winfo_reqwidth()+20
            info=tip.grid_info()
            wrap=max(160,width)
            if int(float(tip.cget('wraplength') or 0))!=wrap:
                tip.configure(wraplength=wrap)
            clear_info=self.clear_cache_button.grid_info()
            if width<need:
                # Even the buttons alone do not fit side by side: stack them
                # and put the hint between the rows.
                if int(clear_info.get('row',0))!=2:
                    self.clear_cache_button.grid_configure(row=2,column=0,columnspan=3,
                                                           sticky='e',pady=(6,0))
                if int(info.get('row',0))!=1:
                    tip.grid_configure(row=1,column=0,columnspan=3,sticky='w',padx=0,pady=(6,0))
            else:
                if int(clear_info.get('row',0))!=0:
                    self.clear_cache_button.grid_configure(row=0,column=2,sticky='e',pady=0)
                if width-need < nametofont('TkDefaultFont',root=self.root).measure(tip.cget('text'))+20:
                    if int(info.get('row',0))!=1:
                        tip.grid_configure(row=1,column=0,columnspan=3,sticky='w',padx=0,pady=(6,0))
                elif int(info.get('row',0))!=0:
                    tip.grid_configure(row=0,column=1,columnspan=1,sticky='w',padx=10,pady=0)
        delete_tools.bind('<Configure>',fit_cache_tip,add='+')
        self._on_viewport(fit_cache_tip)
        tip.grid(row=0,column=1,sticky='w',padx=10)
        fit_cache_tip()
        self.cache_rows={}
        self.cache_summary=ttk.Label(f,text='',wraplength=550);self._adaptive_wrap(self.cache_summary,f,pad=36,source=self.host_canvas);self.cache_summary.pack(anchor='w',pady=(0,8))
        self.cache_inventory_pending=False
        self.inventory_summary=ttk.Label(f,text='Список не загружен',style='Muted.TLabel');self.inventory_summary.pack(anchor='w',pady=(0,8))
        wrap=RoundedPanel(f,self.palette,padding=7,radius=12,fill_key='field',outer_key='panel');wrap.pack(fill='both',expand=True);wrap.grid_propagate(False);wrap.configure(width=280);self.rounded_panels.append(wrap)
        cols=('model','board','ios','build','disk','total','status')
        self.cache_tree=ttk.Treeview(wrap,columns=cols,show='headings',selectmode='browse')
        self.cache_tree.bind('<<TreeviewSelect>>',lambda e:self.update_controls())
        self._heading_rule(wrap,self.cache_tree)
        for col,label,w in zip(cols,('Модель / ProductType','Плата','iOS','Сборка','На диске','В каталоге','Состояние'),(215,75,65,90,80,85,200)):
            self.cache_tree.heading(col,text=label);self.cache_tree.column(col,width=w,minwidth=55,stretch=col in ('model','status'))
        sb=ttk.Scrollbar(wrap,orient='vertical',command=self.cache_tree.yview)
        hs=ttk.Scrollbar(wrap,orient='horizontal',command=self.cache_tree.xview);self.cache_hscroll=hs
        self.cache_tree.configure(yscrollcommand=lambda a,b:self.auto_scroll(sb,a,b),xscrollcommand=lambda a,b:self.auto_scroll(hs,a,b))
        self.cache_tree.grid(row=0,column=0,sticky='nsew');sb.grid(row=0,column=1,sticky='ns');hs.grid(row=1,column=0,sticky='ew');wrap.columnconfigure(0,weight=1);wrap.rowconfigure(0,weight=1)
        self._cache_weights=dict(zip(cols,(215,75,65,90,80,85,200)))
        self.cache_tree.bind('<Configure>',self.fit_cache_columns,add='+')
        self._on_viewport(lambda:self.fit_cache_columns(type('Width',(),{'width':self.cache_tree.winfo_width()})()))
        self.scrollbar_targets[sb]=self.cache_tree;self.scrollbar_targets[hs]=self.cache_tree
        self._register_scroll(self.cache_tree,'y','x')
    def _heading_rule(self, wrap, tree):
        # Static 1 px line under the table heading. Its y is measured once per
        # font/theme and never recalculated during resize; only the width
        # follows the table, so the line cannot drift with the geometry.
        rule=tk.Frame(wrap,bg=self.palette['line'],height=1)
        rules=getattr(self,'_heading_rules',None)
        if rules is None:
            rules=[];self._heading_rules=rules
        rules.append(rule)
        rule._cs_page=getattr(self,'_page_context',None)
        rule._cs_tree=tree
        state={'y':None,'measured':False}
        self_ref=weakref.ref(self); tree_ref=weakref.ref(tree)

        def measure_y():
            window=self_ref(); target=tree_ref()
            if window is None or target is None:return None
            try:
                linespace=window._heading_font_owner.metrics('linespace')
                rows=target.get_children()
                if rows:
                    box=target.bbox(rows[0])
                    if box and box[1]>=linespace:return int(box[1]),True
                return linespace+18,False
            except tk.TclError:
                return None

        def place(_event=None,remeasure=False):
            window=self_ref(); target=tree_ref()
            if window is None or target is None:return
            try:
                node=rule; active=getattr(window,'_active_shell',None)
                while node is not None and node is not active:node=node.master
                if node is None:
                    rule.place_forget()
                    return
                if remeasure or not state['measured']:
                    state['y'],state['measured']=measure_y() or (None,False)
                if state['y'] is None:return
                rule.place(in_=target,x=10,y=max(0,state['y']-1))
                rule.place_configure(width=max(1,target.winfo_width()-20))
                rule.lift()
            except tk.TclError:
                pass
        tree.bind('<Configure>',
                  lambda event:place(event,remeasure=True),add='+')
        wrap.bind('<Configure>',place,add='+')
        rule._cs_place=lambda:place(remeasure=True)
        def cancel(event=None):
            if event is not None and event.widget is not rule:return
            try:rules.remove(rule)
            except ValueError:pass
        rule.bind('<Destroy>',cancel,add='+')
        place()

    def _refresh_heading_rules(self):
        rules=list(getattr(self,'_heading_rules',()))
        if not rules:return
        active=getattr(self,'shells',{}).get(self.current_page)
        for rule in rules:
            try:
                rule.configure(bg=self.palette['line'])
                window=rule
                visible=False
                while window is not None:
                    if window is active:
                        visible=True
                        break
                    window=window.master
                if not visible:
                    # A rule placed with in_= its tree can stay mapped while
                    # its page shell is unmounted; hide it explicitly.
                    rule.place_forget()
                    continue
                place=getattr(rule,'_cs_place',None)
                if place is not None:place()
            except tk.TclError:
                pass

    def fit_cache_columns(self, event):
        try:
            if event.width<50:
                return
            font=self._heading_font_owner
            body=[self.cache_tree.item(i,'values') for i in self.cache_tree.get_children()]
            order=('model','board','ios','build','disk','total','status')
            need={}
            for pos,col in enumerate(order):
                label=str(self.cache_tree.heading(col,'text') or '')
                widest=max([font.measure(label)]+[font.measure(str(row[pos]) if pos<len(row) else '') for row in body])+26
                need[col]=min(380,max(70,widest))
            avail=max(200,int(event.width)-20)
            if sum(need.values())<=avail:
                extra=avail-sum(need.values()); total=sum(self._cache_weights.values())
                for col,w in self._cache_weights.items():
                    need[col]+=int(extra*w/total)
                need['model']+=avail-sum(need.values())
            for col,w in need.items():
                self.cache_tree.column(col,width=max(60,w),minwidth=60,stretch=False)
            self.auto_scroll(self.cache_hscroll,*self.cache_tree.xview())
        except tk.TclError:
            pass

    def refresh_cache_inventory(self):
        if self.busy or self.pending_confirm is not None:
            self.cache_inventory_pending=True;return
        self.cache_inventory_pending=False
        self.start('Чтение локального кеша',self.engine.cache_inventory,self.render_cache_inventory)
    def render_cache_inventory(self,rows):
        self.cache_tree.delete(*self.cache_tree.get_children());self.cache_rows={}
        for r in rows:
            item=self.cache_tree.insert('','end',values=(f"{model_name(r['product'])} · {r['product']}",r['hardware'],r['ios'],r['build'],r['count'],r['total'] if r['total'] is not None else '—',r['note']))
            self.cache_rows[item]=dict(r)
        class _W: width=max(200,self.cache_tree.winfo_width())
        self.fit_cache_columns(_W())
        self.invalidate_layout('Управление кешем')
        self.update_controls()
        self.inventory_summary.configure(text=f"Комплектов: {len(rows)} · пакетов на диске: {sum(r['count'] for r in rows)}" if rows else 'Скачанных комплектов в кеше нет.')
        self._schedule_heading_refresh()
    def delete_selected_cache(self):
        if self.busy or self.pending_confirm is not None:return
        selected=self.cache_tree.selection()
        target=self.cache_rows.get(selected[0]) if len(selected)==1 else None
        if not target:return
        def complete(result):
            self.action_result(result)
            if result.status!='cancelled':
                self.firmware_changed();self.clear_view();self.needs_refresh=True;self.next_retry=0.0
                self.cache_inventory_pending=True
        def reply(ok):
            if ok:
                # Any partial deletion must invalidate the view, even on I/O errors.
                self.start('Удаление комплекта кеша',lambda:self.engine.delete_cache_set(target),complete,mode='cache')
        self.confirm_inline('Удалить комплект кеша','Удалить только выбранный комплект скачанных пакетов? Данные восстановления и iPhone не изменяются.',f"{target.get('product','')} · {target.get('hardware','')} · {target.get('build','')}",reply)

    def build_help(self):
        p=self.page('APN и MMS');f=self.panel(p);f.pack(fill='both',expand=True);self.page_title(f,'APN и MMS · Россия и Беларусь').pack(anchor='w',pady=(0,6))
        raw=self.engine.core.APN_HELP_RU
        blocks=raw.strip().split('\n\n');groups={'Россия':{},'Беларусь':{}};prefix=[];suffix=[]
        for block in blocks:
            lines=block.splitlines();title=lines[0] if lines else ''
            if len(lines)>1 and lines[1].startswith('  Сотовые данные'):
                country='Беларусь' if title.startswith('Беларусь — ') else 'Россия';groups[country][title.removeprefix('Беларусь — ')]=block
            elif any(groups.values()):suffix.append(block)
            else:prefix.append(block)
        country=tk.StringVar(master=self.root,value='Россия');operator=tk.StringVar(master=self.root)
        if any(groups.values()):
            countries=ttk.Frame(f,style='Flat.Panel.TFrame');countries.pack(fill='x',pady=(0,4))
            self.apn_country_buttons=self.choice_buttons(countries,country,(('Россия','Россия'),('Беларусь','Беларусь')))
            ops=ttk.Frame(f,style='Flat.Panel.TFrame');ops.pack(fill='x',pady=(0,4))
        footer=self.panel(self.page_footer_frames['APN и MMS'],padding=7);footer.pack(fill='x')
        self.apn_copy_button=self.btn(footer,'Копировать настройки',lambda:self.copy_text(groups[country.get()].get(operator.get(),raw)));self.apn_copy_button.pack(side='right')
        area,self.apn_text=self.text_area(f);area.pack(fill='both',expand=True)
        def show(*_):
            value=groups[country.get()].get(operator.get())
            self.set_text(self.apn_text,'\n\n'.join(prefix+[value]+suffix) if value else raw)
        ops_layout={'two':None};wrap_cache={}
        def fit_ops(event=None):
            buttons=list(getattr(self,'apn_operator_buttons',{}).values())
            if not buttons:return
            width=self.fit_width(event,ops,'APN и MMS',32)
            if width<=20:return
            if hasattr(self,'apn_country_buttons'):
                self.fit_choice_row(countries,self.apn_country_buttons,width)
            font=nametofont('TkDefaultFont',root=self.root)
            named=list(self.apn_operator_buttons.items())
            if not named:return
            # Decide from the unwrapped requests captured at creation, so
            # wrapping and unwrapping on successive Configure events cannot
            # oscillate between layouts.
            # Clam adds padding and a minimum width; the margin keeps the
            # two-column choice conservative at any font size.
            font_size=applied_font_size(font,self.font_size.get())
            widest_key=(tuple(name for name,_ in named),font_size)
            widest=wrap_cache.get(widest_key)
            if widest is None:
                widest=max(font.measure(name) for name,_ in named)+40
                wrap_cache[widest_key]=widest
            two_columns=widest*2+16<=width
            # A previous two-column uniform grid would otherwise keep two
            # equal columns wide enough for the old layout and stretch a
            # spanning button past the viewport.
            mode_changed=ops_layout['two']!=two_columns
            if mode_changed:
                ops_layout['two']=two_columns
                for column in (0,1):
                    ops.columnconfigure(column,weight=0,uniform='')
                if two_columns:
                    ops.columnconfigure(0,weight=1,uniform='apn')
                    ops.columnconfigure(1,weight=1,uniform='apn')
                else:
                    ops.columnconfigure(0,weight=1)
            budget=max(60,width-12)
            for i,(name,button) in enumerate(named):
                if two_columns:
                    label=name
                else:
                    key=(name,font_size,budget)
                    label=wrap_cache.get(key)
                    if label is None:
                        label=self.wrapped_label(name,budget,font)
                        if len(wrap_cache)>200:wrap_cache.clear()
                        wrap_cache[key]=label
                if label and str(button.cget('text'))!=label:
                    button.configure(text=label)
                if mode_changed:
                    target=(i//2,i%2,1) if two_columns else (i,0,2)
                    button.grid_configure(row=target[0],column=target[1],columnspan=target[2],
                                          padx=2,pady=2)
        def select_country(*_):
            for child in ops.winfo_children():
                self._forget_focus_gate(child)
                child.destroy()
            self.apn_operator_buttons={};ops_layout['two']=None
            choices=groups[country.get()]
            for i,name in enumerate(choices):
                button=self.btn(ops,name,lambda n=name:operator.set(n))
                button.grid(row=i//2,column=i%2,sticky='ew',padx=2,pady=2);self.apn_operator_buttons[name]=button
            ops.columnconfigure(0,weight=1);ops.columnconfigure(1,weight=1)
            operator.set(next(iter(choices),''))
            self.invalidate_layout('APN и MMS')
            fit_ops()
            # Buttons created after startup must obey the same focus gate.
            self._install_focus_gate()
        if any(groups.values()):ops.bind('<Configure>',fit_ops,add='+');self._on_viewport(fit_ops)
        def select_operator(*_):
            for name,b in getattr(self,'apn_operator_buttons',{}).items():b.configure(style='Primary.TButton' if name==operator.get() else 'TButton')
            show()
        self.watch(operator,select_operator)
        if any(groups.values()):self.watch(country,select_country);select_country()
        else:show()

    def build_log(self):
        p=self.page('Журнал операций');f=self.panel(p);f.pack(fill='both',expand=True);self.page_title(f,'Журнал операций').pack(anchor='w',pady=(0,4))
        tools=ttk.Frame(f,style='Flat.Panel.TFrame');tools.pack(fill='x')
        saved_button=self.btn(tools,'Прочитать сохранённый журнал',self.read_log,guard=True)
        copy_button=self.btn(tools,'Копировать',lambda:self.copy_text(self.log_text.get('1.0','end-1c')))
        folder_button=self.btn(tools,'Открыть папку журналов',lambda:open_folder(self.engine.core.log_dir()))
        self.log_folder_button=folder_button
        saved_button.grid(row=0,column=0,sticky='w',padx=(0,6))
        copy_button.grid(row=0,column=1,sticky='w',padx=(0,6))
        folder_button.grid(row=0,column=2,sticky='w')
        font=nametofont('TkDefaultFont',root=self.root)
        labels={saved_button:'Прочитать сохранённый журнал',
                copy_button:'Копировать',
                folder_button:'Открыть папку журналов'}
        def fit_tools(event=None):
            width=self.fit_width(event,tools,'Журнал операций',26)
            if width<=20:return
            for button,text in ((saved_button,labels[saved_button]),
                                (copy_button,labels[copy_button]),
                                (folder_button,labels[folder_button])):
                button.configure(width=0)
                if str(button.cget('text'))!=text:button.configure(text=text)
            def measured(button,text):
                current=str(button.cget('text'))
                current_width=max((font.measure(line)
                                   for line in current.splitlines()),default=0)
                insets=max(0,button.winfo_reqwidth()-current_width)
                return insets+font.measure(text),insets
            saved_raw,saved_inset=measured(saved_button,labels[saved_button])
            copy_raw,copy_inset=measured(copy_button,labels[copy_button])
            folder_raw,folder_inset=measured(folder_button,labels[folder_button])
            if width>=saved_raw+copy_raw+folder_raw+12:
                targets=[(0,0,1),(0,1,1),(0,2,1)]
                budgets=(width,width,width);gaps=(6,6,0)
            elif width>=saved_raw+copy_raw+6:
                targets=[(0,0,1),(0,1,1),(1,0,2)]
                budgets=(max(60,width-copy_raw-6),width,width);gaps=(6,0,0)
            elif max(saved_raw,copy_raw)+folder_raw+6<=width:
                targets=[(0,0,1),(1,0,1),(1,1,1)]
                budgets=(width,max(60,width-folder_raw-6),width);gaps=(0,6,0)
            else:
                targets=[(0,0,1),(1,0,1),(2,0,1)]
                budgets=(width,width,width);gaps=(0,0,0)
            for button,(budget,text,inset) in zip(
                    (saved_button,copy_button,folder_button),
                    zip(budgets,
                        (labels[saved_button],labels[copy_button],
                         labels[folder_button]),
                        (saved_inset,copy_inset,folder_inset))):
                label=self.wrapped_label(text,budget,font,inset=inset)
                if str(button.cget('text'))!=label:
                    button.configure(text=label)
            for button,(row,column,columnspan),gap in zip(
                    (saved_button,copy_button,folder_button),targets,gaps):
                info=button.grid_info()
                current=(int(info.get('row',0)),int(info.get('column',0)),
                         int(info.get('columnspan',1)))
                padx=(0,gap) if gap else 0
                raw_pad=info.get('padx',0)
                if isinstance(raw_pad,(tuple,list)):
                    current_pad=tuple(int(value) for value in raw_pad)
                else:
                    current_pad=(int(raw_pad),int(raw_pad))
                want_pad=(0,gap) if gap else (0,0)
                if current!=(row,column,columnspan) or current_pad!=want_pad:
                    button.grid_configure(row=row,column=column,columnspan=columnspan,
                                          sticky='w',padx=padx,
                                          pady=0 if row==0 else (4,0))
            self._sync_page_scroll()
        tools.bind('<Configure>',fit_tools,add='+');self._on_viewport(fit_tools)
        fit_tools()
        a,self.log_text=self.text_area(f);a.pack(fill='both',expand=True,pady=(4,0))
        self._journal_attach(self.log_text)

    def build_settings(self):
        p=self.page('Настройки');f=self.panel(p);f.pack(fill='both',expand=True)
        self.page_title(f,'Настройки оформления').pack(anchor='w')
        self.theme_labels={'system':'Системная','dark':'Тёмная','light':'Светлая'}
        self.theme_choice=tk.StringVar(master=self.root,value=self.theme_labels[self.theme_mode])
        self.theme_caption=ttk.Label(f,text='Тема');self.theme_caption.pack(anchor='w',pady=(15,4))
        theme_row=ttk.Frame(f,style='Flat.Panel.TFrame');theme_row.pack(fill='x')
        row_caption=ttk.Label(theme_row,text='Тема');row_caption.grid_remove()
        self.theme_buttons=self.choice_buttons(theme_row,self.theme_choice,tuple((self.theme_labels[k],self.theme_labels[k]) for k in ('system','light','dark')))
        theme_list=list(self.theme_buttons.values())
        system,light,dark=theme_list
        for button in theme_list:button.pack_forget()
        for i,button in enumerate(theme_list):
            button.grid(row=0,column=i,sticky='ew',padx=(0 if i==0 else 4,0))
            theme_row.columnconfigure(i,weight=1,uniform='theme')
        def fit_theme(event=None):
            width=self.fit_width(event,theme_row,'Настройки',26)
            if width<=20:return
            # One uniform row needs three equal cells; when even the
            # two-column caption row is too wide, keep the single column.
            need=3*max(button.winfo_reqwidth()+(0 if index==0 else 4)
                       for index,button in enumerate(theme_list))
            compact=(max(row_caption.winfo_reqwidth(),light.winfo_reqwidth())+4
                     +max(system.winfo_reqwidth(),dark.winfo_reqwidth())<=width)
            if compact:
                self.theme_caption.pack_forget()
                for column in range(3):theme_row.columnconfigure(column,weight=0,uniform='')
                theme_row.columnconfigure(0,weight=1,uniform='theme-compact')
                theme_row.columnconfigure(1,weight=1,uniform='theme-compact')
                row_caption.grid(row=0,column=0,sticky='w',padx=0,pady=(15,0))
                system.grid_configure(row=0,column=1,columnspan=1,sticky='ew',
                                      padx=(4,0),pady=(15,0))
                light.grid_configure(row=1,column=0,columnspan=1,sticky='ew',
                                     padx=0,pady=(4,0))
                dark.grid_configure(row=1,column=1,columnspan=1,sticky='ew',
                                    padx=(4,0),pady=(4,0))
                return
            row_caption.grid_remove()
            if not self.theme_caption.winfo_manager():
                self.theme_caption.pack(anchor='w',pady=(15,4),before=theme_row)
            stacked=width<need
            for i,button in enumerate(theme_list):
                if stacked:
                    button.grid_configure(row=i,column=0,columnspan=3,
                                          sticky='ew',padx=0,pady=(0 if i==0 else 4,0))
                else:
                    button.grid_configure(row=0,column=i,columnspan=1,
                                          sticky='ew',padx=(0 if i==0 else 4,0),pady=0)
        theme_row.bind('<Configure>',fit_theme,add='+');self._on_viewport(fit_theme)
        fit_theme()
        size_label=ttk.Label(f,text=f'Размер шрифта (8–{self.max_font})')
        self._adaptive_wrap(size_label,f,source=self.host_canvas)
        size_label.pack(anchor='w',pady=(15,4))
        font_row=ttk.Frame(f,style='Flat.Panel.TFrame');font_row.pack(anchor='w')
        def step(delta):
            try:n=int(self.font_size.get())
            except (ValueError,tk.TclError):n=11
            self.font_size.set(max(8,min(self.max_font,n+delta)))
        minus=self.btn(font_row,'−',lambda:step(-1),guard=True)
        minus.configure(width=2);minus.pack(side='left',padx=(0,5))
        plus=self.btn(font_row,'+',lambda:step(1),guard=True)
        plus.configure(width=2);plus.pack(side='left',padx=5)
        self.font_spin=ttk.Spinbox(font_row,from_=8,to=self.max_font,textvariable=self.font_size,width=4)
        self.font_spin.pack(side='left',before=plus)
        self.preview_title=ttk.Label(f,text='Предварительный просмотр',style='Muted.TLabel')
        self._adaptive_wrap(self.preview_title,f,source=self.host_canvas)
        self.preview_title.pack(anchor='w',pady=(18,4))
        self._settings_preview_hidden=False
        from tkinter import font as tkfont
        family=nametofont('TkDefaultFont',root=self.root).actual('family'); size=self.font_size.get()
        self._preview_font_owner=tkfont.Font(root=self.root,family=family,size=size)
        self.font_preview=ttk.Label(f,text='CarrierSelector · Операторские пакеты',font=str(self._preview_font_owner.name));self._adaptive_wrap(self.font_preview,f,source=self.host_canvas)
        self.font_preview.pack(anchor='w',pady=(0,8))
        self.watch(self.font_size,self.update_font_preview)
        self.update_font_preview()
        apply_button=self.btn(f,'Применить и сохранить',self.save_settings,primary=True)
        apply_button.configure(width=0);apply_button.pack(anchor='e',pady=12)
        def fit_apply(event=None):
            width=self.fit_width(event,f,'Настройки',32)
            if width<=20:return
            text=self.wrapped_label('Применить и сохранить',max(1,width-40),
                                    nametofont('TkDefaultFont',root=self.root))
            if str(apply_button.cget('text'))!=text:
                apply_button.configure(text=text)
        self._on_viewport(fit_apply);fit_apply()
        def fit_settings_height(event=None):
            canvas=self.page_canvases['Настройки']
            height=canvas.winfo_height()
            if height<=20:return
            title_h=self.preview_title.winfo_reqheight()
            preview_h=self.font_preview.winfo_reqheight()
            cost=18+4+title_h+8+preview_h
            visible=bool(self.preview_title.winfo_manager())
            if visible and f.winfo_reqheight()>height:
                self.preview_title.pack_forget();self.font_preview.pack_forget()
                self._settings_preview_hidden=True
            elif not visible and f.winfo_reqheight()+cost<=height:
                self.preview_title.pack(anchor='w',pady=(18,4),before=apply_button)
                self.font_preview.pack(anchor='w',pady=(0,8),before=apply_button)
                self._settings_preview_hidden=False
        canvas=self.page_canvases['Настройки']
        canvas.bind('<Configure>',fit_settings_height,add='+')
        self._on_viewport(fit_settings_height)
        fit_settings_height()
    def update_font_preview(self,*_):
        try:n=int(self.font_size.get())
        except (ValueError,tk.TclError):return
        if 8<=n<=self.max_font:
            family=nametofont('TkDefaultFont',root=self.root).actual('family')
            self._preview_font_owner.configure(family=family,size=n)

    def build_about(self):
        p=self.page('О программе');f=self.panel(p);f.pack(fill='both',expand=True)
        ttk.Label(f,image=getattr(self,'logo','')).pack(anchor='w',pady=(0,4))
        self.page_title(f,WINDOW_TITLE).pack(anchor='w',pady=(0,8))
        self.btn(f,'Репозиторий проекта',lambda:webbrowser.open(GITHUB)).pack(anchor='w')

    @staticmethod
    def timestamp(text):
        stamp=datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S')
        return ''.join(f'[{stamp}] {line}\n' if line.strip() else '\n' for line in str(text).splitlines())
    def emit(self,text):
        text=self._install_hint(text)
        # ROLLBACK uses two independent core operations, each with its own
        # restart. Number only their actual restart messages in the GUI;
        # leave the core transcript and standalone operations unchanged.
        if self.busy and self.mode=='write' and self.operation_label=='Откат обновления':
            text=text.replace('Пакеты сброса отправлены. Перезагружаю iPhone один раз...',
                              'Пакеты сброса отправлены. Перезагрузка 1 из 2…')
            text=text.replace('Пакеты отправлены. Перезагружаю iPhone один раз...',
                              'Пакеты восстановления отправлены. Перезагрузка 2 из 2…')
        elif self.busy and self.mode=='write' and self.operation_label=='Продолжение отката':
            text=text.replace('Пакеты отправлены. Перезагружаю iPhone один раз...',
                              'Пакеты восстановления отправлены. Перезагрузка 1 из 1…')
        clean=self.engine.core.scrub(str(text)).strip()
        if clean and self.busy and self.mode in ('write','download','cache','read','check'):
            line=clean.splitlines()[-1]
            self.operation_stage=line
            if line.startswith('Ошибка'):
                self.last_error_text=line
            self.events.put(('status',f"● {self.operation_label} · {line} · действия заблокированы"))
        try:self.engine.core.log('gui_message',message=clean)
        except Exception:pass
        self.events.put(('log',self.timestamp(clean)))
    def ask(self,prompt,transcript):
        if self._closing:return False
        done=threading.Event();answer=[];self.events.put(('ask',(prompt,transcript,done,answer)))
        while not done.wait(0.05):
            if self._closing:return False
        return bool(answer and answer[0])
    def start(self,label,work,callback=None,*,mode='read',invalidate=False):
        if self.busy or self.pending_confirm is not None:return
        if mode in ('write','cache','download','check'):self.dismiss_result()
        self.usb_epoch+=1;self.busy=True;self.mode=mode;self.operation_mode=mode;self.operation_label=label;self.operation_stage='';self.last_error_text='';self.cancel.clear();self.awaiting_unlock=False
        if mode in ('write','download','cache','check'):
            self.set_operation_state('running',label+' · выполняется · действия заблокированы')
        else:
            if self.operation_state not in ('success','error','cancelled'):
                self.status_label.configure(style='Muted.TLabel')
                self.status.set(label+'…')
        self.log.append(self.timestamp(label+' · начало операции'));self.update_log()
        self.update_controls()
        def worker():
            try:
                with self.engine.callbacks(self.emit,self.ask):
                    result=work()
                    if mode=='write':
                        operation={'RESET':'RESET','Сброс привязок':'RESET',
                                   'INSTALL':'INSTALL','Привязка пакетов':'INSTALL',
                                   'UPDATE':'UPDATE','Обновление привязок':'UPDATE',
                                   'ROLLBACK':'ROLLBACK','Откат обновления':'ROLLBACK','Продолжение отката':'ROLLBACK'}.get(label,'INSTALL')
                        result=operation_outcome(operation,result,self.engine.transcript)
                self.events.put(('done',(label,callback,result,None,invalidate)))
            except (SystemExit,KeyboardInterrupt):
                raise
            except BaseException as exc:
                # asyncio.CancelledError is a BaseException, not an Exception:
                # a transport cancellation used to kill the worker without a
                # done event, leaving busy=True and the window unclosable.
                if type(exc).__name__=='CancelledError':
                    error=gui_message('Операция отменена системным транспортом. Разблокируйте iPhone и повторите действие.')
                else:
                    try:error=gui_message(self.engine.core.explain_error(exc))
                    except BaseException:
                        try:error=gui_message(self.engine.core.scrub(exc))
                        except BaseException:error=gui_message(type(exc).__name__)
                try:self.engine.core.log('gui_error',operation=label,error=error)
                except BaseException:pass
                self.events.put(('done',(label,callback,None,error,invalidate)))
        threading.Thread(target=worker,daemon=False,name='carrier-worker').start()
    def drain(self):
        self._cancel_timer('drain_timer')
        if self._closing:return
        try:
            self._drain_events()
            if self.autoload:
                self._refresh_system_theme()
        except Exception as exc:
            # One failed render/callback must not kill the event pump. The
            # queue survives; operation state remains authoritative.
            try:
                message=gui_message(self.engine.core.explain_error(exc))
            except Exception:
                message=str(exc)[:200]
            # A render error is not completion. Only a worker's done event
            # may release its busy guard. Keep navigation/close locked and
            # report the error without authorizing another write.
            state='waiting' if self.pending_confirm is not None else ('running' if self.busy else 'error')
            suffix=' · действия заблокированы' if self.busy else ''
            try:self.set_operation_state(state,self._user_text('Ошибка обработки события: '+message)[:140]+suffix)
            except Exception:pass
            try:self.log.append(self.timestamp('Ошибка обработки события: '+message));self.update_log()
            except Exception:pass
            try:self.update_controls()
            except Exception:pass
        finally:
            if not self._closing:
                # Requested size can change without a Configure event when
                # the page already has an explicit canvas allocation.
                self._schedule_reflow()
                self.drain_timer=self.root.after(40 if self.busy else 100,self.drain)

    def _drain_events(self):
        log_changed=False;processed=0
        for _ in range(100):
            try:kind,data=self.events.get_nowait()
            except queue.Empty:break
            processed+=1
            if kind=='log':self.log.append(data);self.log=self.log[-2000:];log_changed=True
            elif kind=='status':
                if self.busy and self.pending_confirm is None and not (self.operation_label=='Чтение устройства' and self.operation_state in ('success','error','cancelled')):
                    self.status.set(self._user_text(data))
                    self.awaiting_unlock='Разблокируйте iPhone для продолжения восстановления; пакет ещё не отправлен.' in data
                    if self.operation_state=='running':self.status_label.configure(style='Operation.waiting.TLabel' if self.awaiting_unlock else 'Operation.running.TLabel')
            elif kind=='ask':
                try:self.confirm_dialog(*data)
                except Exception as exc:
                    _,_,done,answer=data
                    if not done.is_set():answer.append(False);done.set()
                    self.notice('Ошибка подтверждения',str(exc))
            elif kind=='usb':self.usb_probe=False;self.on_usb(*data)
            elif kind=='system_theme':
                epoch,resolved=data
                if epoch==self._theme_probe_epoch:
                    self._theme_probe_pending=False
                    if self.theme_mode=='system' and not self.busy and self.pending_confirm is None and resolved in THEMES and resolved!=self.theme.get():
                        self.theme.set(resolved);self.configure_style()
            elif kind=='progress':
                done,total,ok,failed=data;self.progress.configure(maximum=max(1,total),value=done)
                elapsed=max(0,int(time.monotonic()-self.download_started));rate=done*60/max(1,elapsed)
                self.progress_text.set(f'Обработано {done}/{total} · проверено {ok} · ошибок {failed} · {elapsed//60}:{elapsed%60:02d} · {rate:.1f} пак./мин'+(' · отмена запрошена' if self.cancel.is_set() else ''))
            elif kind=='done':
                label,callback,result,error,invalidate=data
                completed_mode=getattr(self,'operation_mode','')
                self.busy=False;self.mode='';self.operation_label=''
                if invalidate or error and label=='Чтение устройства':self.clear_view()
                if invalidate:self.needs_refresh=True;self.next_retry=0.0
                if label=='Чтение устройства' and error:self.next_retry=time.monotonic()+2
                if error:
                    preserve=label=='Чтение устройства' and self.operation_state in ('success','error','cancelled')
                    if not preserve:
                        self.set_operation_state('error',f'Ошибка · {label}: {str(error).splitlines()[0][:140]}')
                    self.log.append(self.timestamp(f'{label}: {error}'))
                    if label=='Удаление комплекта кеша':
                        self.cache_inventory_pending=True;self.firmware_changed();self.clear_view();self.needs_refresh=True;self.next_retry=0.0;self.show_result('Удаление не завершено. '+error)
                    elif invalidate:self.show_result('Операция прервана. '+error+' Проверьте текущие профили и журнал; не повторяйте отправку автоматически.')
                    # The single status bar and journal are sufficient;
                    # do not create a second notification through notice().
                else:
                    if completed_mode in ('write','download','cache'):
                        status=getattr(result,'status',None)
                        if completed_mode=='download' and isinstance(result,dict) and result.get('canceled'):
                            self.set_operation_state('cancelled',f'Отменено · {label}')
                        elif status in ('verified','unchanged') or (not hasattr(result,'status') and isinstance(result,dict) and result.get('failed')==0):
                            self.set_operation_state('success',f'Готово · {label}')
                        elif status=='cancelled':
                            self.set_operation_state('cancelled',f'Отменено · {label}')
                        elif completed_mode=='download' and isinstance(result,dict):
                            self.set_operation_state('error',f'Ошибка · {label}: не все пакеты проверены')
                        elif status is None:
                            self.set_operation_state('success',f'Готово · {label}')
                        else:
                            reason=str(getattr(result,'message','') or 'результат не подтверждён')
                            self.set_operation_state('error',f'Ошибка · {label}: {reason}')
                    else:
                        # A device/catalog read must not repaint the result of a
                        # previous install/RESET.
                        if self.operation_state not in ('success','error','cancelled'):
                            if completed_mode=='check':self.operation_state=''
                            self.status_label.configure(style='Muted.TLabel')
                            self.status.set(label+' — завершено')
                    if callback:
                        try:callback(result)
                        except Exception as exc:self.notice('Интерфейс',str(exc))
                self.log.append(self.timestamp(label+(' · ошибка: '+str(error) if error else ' · операция завершена')));self.update_controls();self.update_log()
                if self.cache_inventory_pending and self.current_page=='Управление кешем':self.refresh_cache_inventory()
        if log_changed:self.update_log()
    def state_color(self,state):
        return STATUS_COLORS.get(self.theme.get(),STATUS_COLORS['dark']).get(state,self.palette['line'])

    @staticmethod
    def _install_hint(message):
        return str(message).replace('Отменить можно на следующем шаге: не вводите INSTALL.',
                                    'Отменить можно в окне подтверждения.')

    @staticmethod
    def _user_text(message):
        text=Window._install_hint(message).replace('kOne','SIM 1').replace('kTwo','SIM 2')
        return text.replace('NetworkError: Metadata request failed','не удалось получить метаданные прошивки').replace('Metadata request failed','не удалось получить метаданные прошивки')

    def set_operation_state(self,state,message):
        self.operation_state=state;self.awaiting_unlock=False;message=self._user_text(message).replace('\n',' · ')
        icon={'waiting':'●','running':'●','success':'●','error':'●','cancelled':'●'}.get(state,'●')
        self.status.set(f'{icon} {message}')
        if hasattr(self,'status_label'):
            style=f'Operation.{state}.TLabel' if state in STATUS_COLORS[self.theme.get()] else 'Muted.TLabel'
            if str(self.status_label.cget('style'))!=style:self.status_label.configure(style=style)

    def cancel_pending_confirmation(self,reason):
        if self.pending_confirm is None:return False
        try:self.pending_confirm(False)
        except Exception:pass
        self.set_operation_state('cancelled',f'Отменено · {reason}')
        return True

    def notice(self,title,text):
        # Full errors remain accessible in the journal, not a second window.
        message=gui_message(self.engine.core.scrub(str(text)))
        self.log.append(self.timestamp(f'{title}: {message}'))
        text=self._user_text(f'{title}: {message.splitlines()[0][:140]}' if message else title)
        if self.pending_confirm is not None:self.set_operation_state('waiting',text)
        elif self.busy:self.set_operation_state('running',text)
        else:
            self.status_label.configure(style='Muted.TLabel');self.status.set(text)
        self.update_log()

    def confirmation_details(self,action):
        lines=[];view=self.view or {};d=view.get('device')
        if d:
            lines.append(f"Устройство: {model_name(d.get('product',''))} · {d.get('product','')} · iOS {d.get('version','')} ({d.get('build','')})")
            try:
                from carrier_app import ios_capabilities
                caps = ios_capabilities(d.get('version',''), build=d.get('build',''))
                if caps.get('warning'):
                    lines.append('Предупреждение: ' + str(caps['warning']))
            except Exception:
                pass
        if 'Привязать' in action:
            for i,slot in enumerate(SLOTS,1):
                choice=self.selected_choices().get(slot)
                if not choice:continue
                if isinstance(choice,dict):
                    new=(str(choice.get('identifier',''))+' '+str(choice.get('version',''))).strip()
                else:
                    identifier=str(getattr(choice,'identifier','') or '')
                    version=str(getattr(choice,'version','') or '')
                    new=(identifier+' '+version).strip() or str(choice)
                new=new.replace('com.apple.','')
                old=view.get('lines',{}).get(slot,{})
                current=(str(old.get('profile',''))+' '+str(old.get('version',''))).strip().replace('com.apple.','') or 'нет данных'
                lines.append(f"SIM {i}: {current} → {new}")
        elif 'Сбросить' in action or 'Сброс' in action:
            opts=getattr(self,'actions',{}).get('RESET',(None,))[0] or {}
            for i,slot in enumerate(SLOTS,1):
                selected=opts.get(slot) if hasattr(opts,'get') else None
                if selected is None or not (selected.get() if hasattr(selected,'get') else selected):continue
                old=view.get('lines',{}).get(slot,{})
                current=(str(old.get('profile',''))+' '+str(old.get('version',''))).strip().replace('com.apple.','') or 'нет данных'
                native=str(old.get('native_profile') or 'штатный профиль').replace('com.apple.','')
                lines.append(f"SIM {i}: {current} → {native}")
        return '\n'.join(lines)

    def confirm_dialog(self,prompt,transcript,done,answer):
        action,instruction=confirmation_text(prompt)
        def reply(value):
            if not done.is_set():answer.append(bool(value));done.set()
        try:
            self.confirm_inline(action,instruction,transcript,reply)
        except BaseException:
            reply(False);raise

    def _action_cards(self, action, transcript=''):
        if not self.view:return []
        cards=[]; c=self.engine.core
        if 'Привязать' in action:
            choices=self.selected_choices()
            for i,slot in enumerate(SLOTS,1):
                line=self.view.get('lines',{}).get(slot)
                if not line or not line.get('usable'):continue
                choice=choices.get(slot)
                if choice is None:
                    cards.append({'title':self._sim_title(slot,line),'current':f"{line.get('profile','')} {line.get('version','')}",
                                  'proposed':'без изменений','compatibility':'—','rollback':'—',
                                  'status':'Без изменений','selectable':False,'reason':'Пакет не выбран'})
                    continue
                ident=getattr(choice,'identifier','') if not isinstance(choice,dict) else choice.get('identifier','')
                ver=getattr(choice,'version','') if not isinstance(choice,dict) else choice.get('version','')
                row=next((r for r in self.view.get('rows',[]) if r.get('choice')==choice),{})
                recovery=next((x.strip().split(':',1)[1].strip() for x in transcript.splitlines()
                               if x.strip().startswith(f'SIM {i}:') and ('обратный пакет' in x or 'для безопасного отката подготовлен' in x)), '')
                cards.append({'title':self._sim_title(slot,line),
                              'current':f"{line.get('profile','')} {line.get('version','')}",
                              'proposed':f"{str(ident).removeprefix('com.apple.')} {ver}",
                              'reason':row.get('notes',{}).get(slot,''),
                              'compatibility':'выбранный пакет совместим с платой',
                              'rollback':recovery or 'исходный профиль сохраняется','status':'Будет установлено','selectable':False})
        elif 'Сброс' in action or 'Сбросить' in action:
            opts=self.actions.get('RESET',(None,))[0] if hasattr(self,'actions') else None
            for slot in SLOTS:
                line=self.view.get('lines',{}).get(slot)
                if not line or not line.get('usable'):continue
                selected=bool(opts.get(slot).get()) if opts and opts.get(slot) is not None else False
                cards.append({'title':self._sim_title(slot,line),
                              'current':f"{line.get('profile','')} {line.get('version','')}",
                              'proposed':(line.get('native_profile') or 'Не определён') if selected else 'без изменений',
                              'compatibility':'—','rollback':'удаление привязки' if selected else '—',
                              'baseline':line.get('baseline_profile','') if selected else '',
                              'status':'Будет сброшено' if selected else 'Без изменений',
                              'selectable':False,
                              'reason':'' if selected else 'SIM не выбрана для сброса'})
        return cards

    def _layout_confirmation_buttons(self,frame):
        """Keep confirm/cancel/details visible and reachable at any width."""
        buttons=[w for w in frame.winfo_children() if w.winfo_class()=='TButton']
        if not buttons:return
        cancel=next((b for b in buttons if str(b.cget('text'))=='Отмена'),None)
        primary=next((b for b in buttons if b is not cancel
                      and str(b.cget('style')) in ('Primary.TButton','Danger.TButton')),None)
        if primary is None:primary=buttons[-1]
        others=[b for b in buttons if b is not cancel and b is not primary]
        def place(b,row,column,columnspan=1,sticky='e',padx=0,pady=0):
            # grid_info() raises for a widget that is not grid-managed yet,
            # which happens right after pack_forget.
            if b.winfo_manager()!='grid':
                b.grid_configure(row=row,column=column,columnspan=columnspan,
                                 sticky=sticky,padx=padx,pady=pady)
                return
            info=b.grid_info()
            same=(int(info.get('row',0)),int(info.get('column',0)),
                  int(info.get('columnspan',1)),str(info.get('sticky','')))
            want=(row,column,columnspan,sticky)
            if same!=want:b.grid_configure(row=row,column=column,columnspan=columnspan,
                                           sticky=sticky,padx=padx,pady=pady)
        if getattr(frame,'_cs_fitting',False):
            return
        frame._cs_fitting=True
        try:
            width=frame.winfo_width()
            if width<50:return
            for b in buttons:
                if b.winfo_manager()=='pack':b.pack_forget()
            if not getattr(frame,'_cs_grid_ready',False):
                frame.columnconfigure(0,weight=1)
                frame._cs_grid_ready=True
            others_need=sum(b.winfo_reqwidth() for b in others)+6*len(others)
            actions_need=(cancel.winfo_reqwidth() if cancel is not None else 0)+primary.winfo_reqwidth()+16
            action_column=len(others)
            if cancel is not None and width>=actions_need+others_need:
                column=0
                for b in others:
                    place(b,0,column,sticky='w',padx=(0,6))
                    column+=1
                place(cancel,0,action_column,sticky='e',padx=(0,8))
                place(primary,0,action_column+1,sticky='e')
            elif cancel is not None and width>=actions_need:
                place(cancel,0,action_column,sticky='e',padx=(0,8))
                place(primary,0,action_column+1,sticky='e')
                row=1
                for b in others:
                    place(b,row,0,columnspan=action_column+2,sticky='w',pady=(6,0))
                    row+=1
            else:
                span=action_column+2
                place(primary,0,0,columnspan=span,sticky='e')
                row=1
                if cancel is not None:
                    place(cancel,row,0,columnspan=span,sticky='e',pady=(6,0))
                    row+=1
                for b in others:
                    place(b,row,0,columnspan=span,sticky='w',pady=(6,0))
                    row+=1
        except tk.TclError:
            pass
        finally:
            frame._cs_fitting=False

    def _confirmation_shell(self):
        # Hide the page's own bottom panel; the permanent left column is not
        # affected and the work area above the panel expands.
        footer=self._footer_for(self.current_page)
        self._hidden_footer=footer if footer is not None and footer.winfo_manager() else None
        if self._hidden_footer is not None:
            try:self._hidden_footer.pack_forget()
            except tk.TclError:self._hidden_footer=None
        overlay=tk.Frame(self.host,bg=self.palette['bg'],highlightthickness=0,borderwidth=0)
        overlay.place(relx=0,rely=0,relwidth=1,relheight=1)
        # Remember the full-window layer itself: destroying only the card
        # would leave an invisible, input-blocking overlay behind.
        self.confirm_overlay=overlay
        card=RoundedPanel(overlay,self.palette,padding=13,radius=12)
        self.rounded_panels.append(card)
        self.confirm_frame=card
        card.place(relx=.5,y=0,anchor='n',width=max(1,min(self.host.winfo_width(),960)))
        buttons=ttk.Frame(card,style='Flat.Panel.TFrame',padding=(0,8,0,0));buttons.pack(side='bottom',fill='x')
        body=ttk.Frame(card,style='Flat.Panel.TFrame');body.pack(fill='both',expand=True)
        body.columnconfigure(0,weight=1);body.rowconfigure(0,weight=1)
        canvas=tk.Canvas(body,bg=self.palette['panel'],highlightthickness=0,borderwidth=0,height=1,takefocus=1)
        scrollbar=ttk.Scrollbar(body,orient='vertical',command=canvas.yview)
        canvas.grid(row=0,column=0,sticky='nsew');scrollbar.grid(row=0,column=1,sticky='ns');scrollbar.grid_remove()
        canvas.configure(yscrollcommand=lambda a,b:self.auto_scroll(scrollbar,a,b))
        f=ttk.Frame(canvas,style='Flat.Panel.TFrame',padding=(0,0,0,4))
        item=canvas.create_window(0,0,window=f,anchor='nw')
        self._register_scroll(canvas,'y');self.scrollbar_targets[scrollbar]=canvas
        for key,direction in (('<Prior>',-1),('<Next>',1)):
            canvas.bind(key,lambda e,d=direction:(canvas.yview_scroll(d,'pages'),'break')[1])
        canvas.bind('<Home>',lambda e:(canvas.yview_moveto(0),'break')[1])
        canvas.bind('<End>',lambda e:(canvas.yview_moveto(1),'break')[1])
        pending=[None]
        def fit():
            pending[0]=None
            if not overlay.winfo_exists():return
            width=max(1,min(overlay.winfo_width(),max(960,int(960*self.font_size.get()/11))))
            if int(float(card.place_info()['width']))!=width:card.place_configure(width=width)
            # Reserve the scrollbar width in wrap calculations whether it is
            # visible or not, preventing wrap/scrollbar geometry oscillation.
            wrap=max(120,width-2*card._padding-scrollbar.winfo_reqwidth()-54)
            stack=list(f.winfo_children())
            while stack:
                w=stack.pop();stack.extend(w.winfo_children())
                if isinstance(w,ttk.Label) and int(w.cget('wraplength') or 0)>0 and int(w.cget('wraplength'))!=wrap:
                    w.configure(wraplength=wrap)
            cw=max(1,canvas.winfo_width())
            if float(canvas.itemcget(item,'width'))!=cw:canvas.itemconfigure(item,width=cw)
            requested=max(1,f.winfo_reqheight())
            available=max(1,overlay.winfo_height()-buttons.winfo_reqheight()-2*card._padding)
            height=min(requested,available)
            if int(canvas.cget('height'))!=height:canvas.configure(height=height)
            region=(0,0,cw,requested)
            if tuple(map(float,canvas.tk.splitlist(canvas.cget('scrollregion'))))!=region:canvas.configure(scrollregion=region)
        def schedule(_event=None):
            if pending[0] is None:pending[0]=overlay.after_idle(fit)
        def cleanup(event):
            if event.widget is overlay and pending[0] is not None:
                overlay.after_cancel(pending[0]);pending[0]=None
        for w in (overlay,canvas,f,buttons):w.bind('<Configure>',schedule,add='+')
        overlay.bind('<Destroy>',cleanup,add='+');schedule()
        self._confirm_tab_ids=[]
        for sequence,backward in (('<Tab>',False),('<Shift-Tab>',True),('<ISO_Left_Tab>',True)):
            try:ident=self.root.bind(sequence,lambda e,b=backward:self._confirmation_tab(b),add='+')
            except tk.TclError:continue
            self._confirm_tab_ids.append((sequence,ident))
        return overlay,f,buttons

    def _destroy_confirmation(self,overlay):
        for sequence,ident in getattr(self,'_confirm_tab_ids',[]):
            try:self.root.unbind(sequence,ident)
            except tk.TclError:pass
        self._confirm_tab_ids=[]
        if getattr(self,'confirm_overlay',None) is overlay:
            self.confirm_overlay=None
        def inside(widget):
            while widget is not None:
                if widget is overlay:return True
                widget=widget.master
            return False
        for mapping in (self.scroll_controllers,self.scrollbar_targets):
            for widget in list(mapping):
                if inside(widget):mapping.pop(widget,None)
        self.text_widgets[:]=[w for w in self.text_widgets if not inside(w)]
        self.rounded_panels[:]=[w for w in self.rounded_panels if not inside(w)]
        overlay.destroy()

    @_confirmation_cleanup
    def confirm_inline(self,action,instruction,transcript,reply):
        cards=self._action_cards(action,transcript)
        if cards and ('Привязать' in action or 'Сброс' in action or 'Сбросить' in action):
            self.confirm_sim_cards(action,instruction,cards,reply,transcript=transcript)
            return
        if self.pending_confirm is not None:
            reply(False);return
        self.set_operation_state('waiting','Требуется ваше подтверждение')
        self.confirm_requires_device=any(word in action for word in ('Привязать','Сбросить','Сброс','Обновить','Откатить'))
        old_page=self.current_page
        self._remember_focus()
        outer,f,buttons=self._confirmation_shell()
        f.columnconfigure(0,weight=1);f.rowconfigure(4,weight=0)
        self.confirm_title=ttk.Label(f,text=action,style='Operation.waiting.Title.TLabel');self.confirm_title.grid(row=1,column=0,sticky='w',pady=(0,5))
        ttk.Label(f,text=instruction,wraplength=550,justify='left').grid(row=2,column=0,sticky='ew',pady=(0,6))
        details=self.confirmation_details(action)
        if details:
            ttk.Label(f,text=details,wraplength=550,justify='left',style='Muted.TLabel').grid(row=3,column=0,sticky='ew',pady=(0,7))
        area,t=self.text_area(f);area.grid(row=4,column=0,sticky='ew')
        from gui_polish import confirmation_summary
        transcript=self._install_hint(transcript)
        summary=confirmation_summary(transcript,self.view)
        text=summary or 'Проверьте выбранное действие.'
        t.configure(height=max(2,min(8,text.count(chr(10))+1)))
        self.set_text(t,text);t.see('1.0')
        def finish(value):
            if self.pending_confirm is not finish:return
            self.pending_confirm=None;self.confirm_frame=None;self.confirm_overlay=None;self.confirm_reply=None
            approved=bool(value)
            try:
                self.root.unbind('<Escape>',escape_id);self._confirm_escape_id=None
                self._destroy_confirmation(outer)
                if not value:self.set_operation_state('cancelled',f'Отменено · {action}')
                if self.busy and value:
                    self.set_operation_state('running',self.operation_label+' · выполняется · действия заблокированы')
                # Release the core caller before returning to a cache page:
                # its autoload refresh must not win the busy-lock race.
                reply(approved)
            finally:
                try:
                    self._restore_footer()
                    self._display_page(old_page)
                    self.update_controls();self._restore_focus()
                except Exception:pass
        self.pending_confirm=finish;self.confirm_reply=reply
        danger=any(word in action for word in ('Сброс','Сбро','Удал','Очист'))
        self.btn(buttons,action,lambda:finish(True),primary=True,danger=danger).pack(side='right')
        cancel=self.btn(buttons,'Отмена',lambda:finish(False));cancel.pack(side='right',padx=8)
        if transcript and summary!=transcript.strip():
            expanded=tk.BooleanVar(master=self.root,value=False)
            def toggle():
                expanded.set(not expanded.get());self.set_text(t,transcript.strip() if expanded.get() else summary);t.see('1.0')
                detail.configure(text='Скрыть подробности' if expanded.get() else 'Подробности проверки')
            detail=self.btn(buttons,'Подробности проверки',toggle);detail.pack(side='left')
        self._layout_confirmation_buttons(buttons)
        buttons.bind('<Configure>',lambda e:self._layout_confirmation_buttons(buttons),add='+')
        escape_id=self.root.bind('<Escape>',lambda e:(finish(False),'break')[1],add='+')
        self._confirm_escape_id=escape_id
        self.update_controls();cancel.focus_set()

    def poll_usb(self):
        self._cancel_timer('usb_timer')
        if self._closing:return
        if (not self.busy or self.pending_confirm is not None) and not self.usb_probe:
            self.usb_probe=True;epoch=self.usb_epoch
            def probe():
                try:ids=read_usb_ids();error=None
                except Exception:ids=None;error=True
                self.events.put(('usb',(epoch,ids,error)))
            threading.Thread(target=probe,daemon=True,name='usb-monitor').start()
        if not self._closing:self.usb_timer=self.root.after(750,self.poll_usb)

    def on_usb(self,epoch,ids,error):
        if epoch!=self.usb_epoch:return
        if self.pending_confirm is not None:
            if self.confirm_requires_device and (error or len(ids)!=1 or ids!=self.usb_ids):
                self.cancel_pending_confirmation('устройство изменилось')
            return
        if self.busy:return
        if error:
            if self.view:self.clear_view()
            self.usb_ids=None;self.needs_refresh=True
            if self.operation_state not in ('success','error','cancelled'):
                self.status.set('Не удалось проверить подключение USB. Повторяем проверку.')
            return
        changed=ids!=self.usb_ids;self.usb_ids=ids
        if len(ids)!=1:
            if self.view or changed:self.clear_view()
            if self.operation_state not in ('success','error','cancelled'):
                self.status.set('Подключите один разблокированный iPhone по USB' if not ids else 'Подключено несколько iPhone. Оставьте один.')
            return
        # A manual read may have completed after the last USB poll. Compare
        # against the actual identity read, not only the previous poll.
        mismatch=bool(self.view and self.engine.last_read_usb_id!=ids[0])
        if changed or mismatch or self.needs_refresh or (not self.view and time.monotonic()>=self.next_retry):
            if mismatch:self.clear_view()
            self.needs_refresh=False;self.refresh()

    def refresh(self):
        if self.busy:return
        self.clear_view();self.start('Чтение устройства',self.engine.refresh,self.set_view)
    def clear_view(self):
        self.view=None
        if hasattr(self,'device_label'):
            self.set_device_art(None)
            self.device_label.configure(text='Нет актуальных данных iPhone')
            for i,(s,l) in enumerate(self.sim_labels.items(),1):self.sim_titles[s].configure(text=f'SIM {i}');l.configure(text='Нет актуальных данных');self.plan_vars[s].set(UNCHANGED);self.plan_boxes[s].configure(values=[UNCHANGED])
            for opts,_,_ in getattr(self,'actions',{}).values():
                for v in opts.values():v.set(False)
            self.choice_maps={s:{} for s in SLOTS};self.update_reset_cards();self.render_rows();self.update_cache_summary();self.update_controls()
    def set_device_art(self, product):
        self.device_photo = self.device_photo_cache.get(product)
        path = front_image_path(ROOT, product)
        if path and self.device_photo is None:
            try:
                from PIL import Image, ImageTk
                with Image.open(path) as original:
                    im = original.convert('RGBA')
                    im.thumbnail((64, 125) if self._compact_device else (150, 130), Image.Resampling.LANCZOS)
                    self.device_photo = safe_photo_image(im, self.root)
                    self.device_photo_cache[product] = self.device_photo
            except (OSError, ValueError, tk.TclError):
                pass
        self.device_image.configure(image=self.device_photo or '', text='' if self.device_photo else ('Фото отсутствует' if product else ''))
    def set_view(self,view):
        self.view=view;d=view['device'];self.set_device_art(d['product']);self.device_label.configure(text=f"{model_name(d['product'])}\n{d['product']}\niOS {d['version']} ({d['build']})\nПлата: {d['hardware']}\nПодключён")
        for i,s in enumerate(SLOTS,1):
            x=view['lines'].get(s)
            self.sim_titles[s].configure(text=f"SIM {i} · {x['operator']}" if x else f'SIM {i}')
            self.sim_labels[s].configure(text=f"{x['profile']} {x['version']} · {x['status']}\nMCC {x['mcc']} · MNC {x['mnc']}" if x else 'Линия не обнаружена')
            choices={f"{r['identifier']} {r['version']}":r['choice'] for r in view['rows']}
            self.choice_maps[s]=choices;self.plan_vars[s].set(UNCHANGED);self.plan_boxes[s].configure(values=[UNCHANGED,*choices])
        if 'kOne' not in view['lines'] and 'kTwo' in view['lines']:self.filter_slot.set('SIM 2')
        elif self.filter_slot.get()=='SIM 2' and 'kTwo' not in view['lines']:self.filter_slot.set('SIM 1')
        if view.get('warning'):
            if self.operation_state not in ('success','error','cancelled'):
                self.status.set('iPhone подключён. Каталог недоступен. См. журнал.' if not view.get('catalog_ready',True) else 'Каталог может быть неполным. См. журнал.')
            self.emit(view['warning']+'\n')
        self.log.append(self.timestamp(f"Устройство: {model_name(d['product'])} · iOS {d['version']} ({d['build']})"))
        for i,slot in enumerate(SLOTS,1):
            line=view['lines'].get(slot)
            if line:self.log.append(self.timestamp(f"SIM {i} · {line['operator']} · {line['profile']} {line['version']} · {line['status']}"))
        if view.get('catalog_ready',True):self.log.append(self.timestamp(f"Каталог получен: {len(view['rows'])} пакетов"))
        self.log=self.log[-2000:];self.update_log()
        self.update_reset_cards();self.render_rows();self.update_cache_summary();self.update_controls()
        if self.operation_state not in ('success','error','cancelled') and not view.get('warning'):
            self.status.set('iPhone подключён · каталог получен' if view.get('catalog_ready',True) else 'iPhone подключён · каталог недоступен')
    def toggle_reset_card(self,slot):
        check=self.actions['RESET'][1][slot]
        if not check.instate(['disabled']):check.invoke()
        return 'break'
    def update_reset_cards(self):
        if not hasattr(self,'reset_labels'):return
        for i,slot in enumerate(SLOTS,1):
            line=(self.view or {}).get('lines',{}).get(slot)
            check=self.actions['RESET'][1][slot]
            check.configure(text=f"SIM {i} · {line['operator']}" if line else f'SIM {i}')
            if not line:
                text='Линия не обнаружена' if self.view else 'Нет актуальных данных'
            else:
                current=(line['profile']+' '+line['version']).strip()
                text=f"Текущий профиль: {current}\nШтатный профиль после сброса: {line.get('native_profile','Не определён')}"
                if line.get('baseline_profile'):text+='\nСохранённый исходный профиль: '+line['baseline_profile']
                if not line.get('usable'):text+='\nЛиния недоступна'
            self.reset_labels[slot].configure(text=text)
    @staticmethod
    def _wrap_note(text, width=62, lines=3):
        words=str(text).split();result=[];current=''
        for word in words:
            candidate=(current+' '+word).strip()
            if len(candidate)<=width:current=candidate;continue
            if current:result.append(current)
            current=word
            if len(result)==lines:break
        if current and len(result)<lines:result.append(current)
        if not result:return ''
        joined='\n'.join(result)
        if len(joined.replace('\n',' ')) < len(' '.join(words)):joined=joined.rstrip()+'…'
        return joined

    def _star_for_theme(self):
        if not hasattr(self,'_star_cache'):self._star_cache={}
        theme=self.theme.get()
        if theme not in self._star_cache:self._star_cache[theme]=self._make_star()
        return self._star_cache[theme]

    def _make_star(self):
        import math
        from PIL import Image, ImageDraw
        size=56;image=Image.new('RGBA',(size,size));points=[]
        for i in range(10):
            angle=-math.pi/2+i*math.pi/5;r=25 if i%2==0 else 10
            points.append((28+r*math.cos(angle),28+r*math.sin(angle)))
        ImageDraw.Draw(image).polygon(points,fill='#d6a33c' if self.theme.get()=='dark' else '#986700')
        return safe_photo_image(image.resize((14,14),Image.Resampling.LANCZOS),self.root)

    def _mark_active_sim(self):
        if not hasattr(self,'sim_cards'):return
        for i,slot in enumerate(SLOTS,1):
            card=self.sim_cards[slot]
            # Select the actual active line only; missing slots do not look active.
            selected=bool(self.view and self.view['lines'].get(slot) and self.filter_slot.get()==f'SIM {i}')
            if hasattr(card,'set_outline'):card.set_outline('blue' if selected else None)

    def render_rows(self):
        if not hasattr(self,'tree'):return
        self.invalidate_layout('Пакеты')
        self.tree.delete(*self.tree.get_children());self.rowmap={}
        self._mark_active_sim()
        self.assign_button.configure(text='Выбрать пакет для '+self.filter_slot.get())
        if hasattr(self,'_fit_assign'):self._fit_assign()
        if hasattr(self,'bind_button'):self.update_controls()
        if not self.view:self.table_summary.configure(text='Нет актуального каталога');self.row_note.configure(text='');return
        slot='kOne' if self.filter_slot.get()=='SIM 1' else 'kTwo';mode=self.filter_mode.get();q=self.engine.core.normalized_search(self.query.get()).split()
        for r in sorted(self.view['rows'],key=lambda r:slot not in r['recommended']):
            if mode=='Рекомендации' and slot not in r['recommended']:continue
            hay=self.engine.core.normalized_search(' '.join(str(r[k]) for k in ('label','identifier','country','version')))
            if not all(token in hay for token in q):continue
            iid=self.tree.insert('','end',values=(r['label'],r['country'],r['identifier'],r['version'],r['cache']),image=self.star_image if slot in r['recommended'] else '');self.rowmap[iid]=r
        total=len(self.view['rows'])
        self.table_summary.configure(text=f'Показано {len(self.rowmap)} из {total}');self.row_note.configure(text='Выберите строку для просмотра полного названия и примечаний.');self.note_canvas.yview_moveto(0);self.resize_columns(type('Width',(),{'width':self.tree.winfo_width()})())
        self._schedule_heading_refresh()
    def show_row_note(self):
        sel=self.tree.selection();r=self.rowmap.get(sel[0]) if sel else None
        if r:self.row_note.configure(text=r['label']+' · '+r['notes'].get('kOne' if self.filter_slot.get()=='SIM 1' else 'kTwo',''))
        else:self.row_note.configure(text='Выберите строку для просмотра полного названия и примечаний.')
        self.note_canvas.yview_moveto(0)
    def assign_current(self):
        if self.busy or not self.view:return
        sel=self.tree.selection();row=self.rowmap.get(sel[0]) if sel else None;slot='kOne' if self.filter_slot.get()=='SIM 1' else 'kTwo'
        if not row or not self.view['lines'].get(slot,{}).get('usable'):return
        for label,key in self.choice_maps[slot].items():
            if key==row['choice']:self.plan_vars[slot].set(label);break
    def selected_choices(self):return {s:self.choice_maps[s][self.plan_vars[s].get()] for s in SLOTS if self.plan_vars[s].get() in self.choice_maps[s] and self.view and self.view['lines'].get(s,{}).get('usable')}
    def update_bindings(self):
        if self.busy or not self.view:return
        self.start('Проверка обновлений привязок',self.engine.update_binding_plan,self.show_binding_update_plan,mode='check')

    def _sim_title(self,slot,line):
        c=self.engine.core
        try: op=c.operator_name(line) if line else ''
        except Exception: op=''
        op=op or str((line or {}).get('operator') or (line or {}).get('carrier') or '')
        return f"SIM {SLOTS.index(slot)+1}" + (f" · {op}" if op else '')

    @_confirmation_cleanup
    def confirm_sim_cards(self,action,instruction,cards,reply,on_confirm=None,transcript=''):
        if self.pending_confirm is not None:
            reply(False);return
        self.set_operation_state('waiting','Требуется ваше подтверждение')
        self.confirm_requires_device=True
        old_page=self.current_page
        self._remember_focus()
        outer,f,buttons=self._confirmation_shell()
        self.confirm_title=ttk.Label(f,text=action,style='Operation.waiting.Title.TLabel');self.confirm_title.pack(anchor='w',pady=(0,5))
        ttk.Label(f,text=instruction,wraplength=550,justify='left').pack(anchor='w',pady=(0,8))
        details_text='\n'.join(line for line in self.confirmation_details(action).splitlines() if not line.startswith(('SIM 1:', 'SIM 2:')))
        if details_text:
            ttk.Label(f,text=details_text,style='Muted.TLabel',wraplength=550,justify='left').pack(anchor='w',pady=(0,6))
        selections=[]
        for index,card in enumerate(cards):
            box=ttk.Frame(f,style='Flat.Panel.TFrame',padding=(9,7));box.pack(fill='x',pady=3)
            selectable=bool(card.get('selectable'))
            if selectable and on_confirm is not None:
                var=tk.BooleanVar(master=self.root,value=True)
                button=ttk.Button(box,text=card.get('title','SIM'),style='Primary.TButton')
                def toggle_selection(v=var,b=button):
                    v.set(not v.get());b.configure(style='Primary.TButton' if v.get() else 'TButton')
                button.configure(command=toggle_selection);button.pack(fill='x')
                selections.append((card.get('update_index'),var))
            else:
                ttk.Label(box,text=card.get('title','SIM'),font=('TkDefaultFont',self.font_size.get(),'bold')).pack(anchor='w')
            ttk.Label(box,text=card.get('status',''),foreground=self.palette.get('muted'),
                      wraplength=550,justify='left').pack(anchor='w',padx=(24,0))
            unchanged=card.get('status')=='Без изменений'
            if card.get('current') or card.get('proposed'):
                text=f"Сейчас: {card.get('current','—')}"
                if not unchanged:text+=f"\nПредлагается: {card.get('proposed','—')}"
                ttk.Label(box,text=text,
                          wraplength=550,justify='left').pack(anchor='w',padx=(24,0),pady=(2,0))
            if not unchanged and (card.get('compatibility') or card.get('rollback')):
                ttk.Label(box,text=f"Совместимость: {card.get('compatibility','—')}\nОткат: {card.get('rollback','—')}",
                          wraplength=550,justify='left').pack(anchor='w',padx=(24,0),pady=(2,0))
            if card.get('baseline'):
                ttk.Label(box,text='Сохранённый исходный профиль: '+card['baseline'],style='Muted.TLabel',wraplength=550,justify='left').pack(anchor='w',padx=(24,0))
            if card.get('reason'):
                ttk.Label(box,text=self._user_text(card['reason']),style='Muted.TLabel',wraplength=550,
                          justify='left').pack(anchor='w',padx=(24,0),pady=(2,0))
            details=card.get('details') or []
            if details:
                textvar=tk.StringVar(master=self.root,value='\n'.join(details))
                detail_holder=RoundedPanel(box,self.palette,padding=6,radius=12,fill_key='field',outer_key='panel')
                self.rounded_panels.append(detail_holder)
                detail=tk.Text(detail_holder,height=3,wrap='word',relief='flat',borderwidth=0,font='TkTextFont',
                               highlightthickness=0,bg=self.palette['field'],fg=self.palette['fg'])
                detail.insert('1.0',textvar.get());detail.configure(state='disabled')
                detail.pack(fill='both',expand=True)
                detail_holder.pack_forget()
                def toggle(w=detail_holder):
                    if w.winfo_ismapped():w.pack_forget()
                    else:w.pack(fill='x',padx=(24,0),pady=(4,0))
                self.btn(box,'Технические подробности',toggle).pack(anchor='w',padx=(24,0),pady=(3,0))
        transcript=self._install_hint(transcript)
        warnings=[line.strip() for line in transcript.splitlines() if line.strip().startswith('⚠')]
        if warnings:
            # Keep all warning text visible in the existing confirmation body.
            # A label wraps in the normal UI font and grows with its contents;
            # long warnings use the outer confirmation's existing scrollbar.
            ttk.Label(f,text='\n'.join(self._user_text(x) for x in warnings),font='TkDefaultFont',style='Confirmation.Warning.TLabel',
                      wraplength=550,justify='left',padding=(8,6)).pack(fill='x',pady=(2,0))
        holder=RoundedPanel(f,self.palette,padding=6,radius=12,fill_key='field',outer_key='panel')
        self.rounded_panels.append(holder);self.confirm_text_holder=holder
        self.confirm_text=tk.Text(holder,height=3,wrap='word',relief='flat',borderwidth=0,font='TkTextFont',
                                  highlightthickness=0,bg=self.palette['field'],fg=self.palette['fg'])
        self.confirm_text.insert('1.0',self.engine.core.scrub(transcript) if transcript else 'Технические подробности раскрываются в карточках SIM.')
        self.confirm_text.configure(state='disabled')
        detail_bar=ttk.Scrollbar(holder,command=self.confirm_text.yview)
        self.confirm_text.configure(yscrollcommand=lambda a,b:self.auto_scroll(detail_bar,a,b))
        self.confirm_text.grid(row=0,column=0,sticky='nsew');detail_bar.grid(row=0,column=1,sticky='ns')
        holder.columnconfigure(0,weight=1);holder.rowconfigure(0,weight=1)
        self._register_scroll(self.confirm_text,'y');self.scrollbar_targets[detail_bar]=self.confirm_text
        holder.pack_forget()
        if transcript:
            def toggle_transcript():
                if holder.winfo_ismapped():holder.pack_forget()
                else:holder.pack(fill='x',pady=(4,0))
            self.btn(buttons,'Подробности проверки',toggle_transcript).pack(side='left')
        escape_id=None
        def finish(value):
            nonlocal escape_id
            if self.pending_confirm is not finish:return
            selected=[i for i,var in selections if var.get() and i is not None]
            if value and on_confirm is not None and not selected:
                self.notice('Обновление','Не выбрана ни одна SIM для обновления');return
            self.pending_confirm=None;self.confirm_frame=None;self.confirm_overlay=None;self.confirm_reply=None
            try:
                if escape_id is not None:
                    try:self.root.unbind('<Escape>',escape_id);self._confirm_escape_id=None
                    except tk.TclError:pass
                self._destroy_confirmation(outer)
                if not value:self.set_operation_state('cancelled',f'Отменено · {action}')
                if self.busy and value:
                    self.set_operation_state('running',self.operation_label+' · выполняется · действия заблокированы')
                if value and on_confirm is not None:on_confirm(selected)
                else:reply(bool(value))
            finally:
                try:
                    self._restore_footer()
                    self._display_page(old_page)
                    self.update_controls();self._restore_focus()
                except Exception:pass
        self.pending_confirm=finish;self.confirm_reply=reply
        danger=any(word in action for word in ('Сброс','Сбро','Удал','Очист'))
        self.btn(buttons,action,lambda:finish(True),primary=True,danger=danger).pack(side='right')
        cancel=self.btn(buttons,'Отмена',lambda:finish(False));cancel.pack(side='right',padx=8)
        self._layout_confirmation_buttons(buttons)
        buttons.bind('<Configure>',lambda e:self._layout_confirmation_buttons(buttons),add='+')
        escape_id=self.root.bind('<Escape>',lambda e:(finish(False),'break')[1],add='+')
        self._confirm_escape_id=escape_id
        self.update_controls();cancel.focus_set()

    def show_binding_update_plan(self,plan):
        blockers=plan.get('blockers') or []
        updates=plan.get('updates') or []
        if blockers and not updates:
            details='Обновление привязок заблокировано:\n'+'\n'.join(blockers+(plan.get('no_update') or []))
            reason=' · нет доступа к метаданным прошивки' if any('Metadata request failed' in str(x) for x in blockers) else ''
            self.set_operation_state('error','Обновление привязок заблокировано'+reason+' · см. журнал')
            self.show_result(details)
            return
        if not updates:
            text='Обновления не требуются.\n'+'\n'.join(plan.get('no_update') or [])
            self.set_operation_state('success','Обновления привязок не требуются')
            self.show_result(text)
            return
        by_slot={item.get('slot'):item for item in updates}
        update_by_slot={}
        no_by_slot={}
        for text in plan.get('no_update') or []:
            for n,slot in enumerate(SLOTS,1):
                if str(text).startswith(f'SIM {n}'):no_by_slot.setdefault(slot,[]).append(text)
        for text in blockers:
            for n,slot in enumerate(SLOTS,1):
                if str(text).startswith(f'SIM {n}'):update_by_slot.setdefault(slot,[]).append(text)
        cards=[]
        for slot in SLOTS:
            line=(self.view or {}).get('lines',{}).get(slot)
            item=by_slot.get(slot)
            if item:
                current=f"{str(item['line'].get('bundle_identifier','')).removeprefix('com.apple.')} {item['line'].get('bundle_version','')}"
                proposed=str((item.get('profile') or {}).get('label') or (item.get('profile') or {}).get('version',''))
                cards.append({'title':self._sim_title(slot,item.get('line')),
                              'current':current,'proposed':proposed,
                              'compatibility':str((item.get('profile') or {}).get('compatibility','технически совместим')),
                              'rollback':'подписанный пакет найден; проверяется перед отправкой',
                              'status':'Доступна более новая версия · на ваш риск','selectable':True,
                              'update_index':updates.index(item),
                              'details':item.get('changes') or []})
                update_by_slot.setdefault(slot,[])
            else:
                reasons=update_by_slot.get(slot,[])+no_by_slot.get(slot,[])
                if line:
                    current=f"{line.get('profile','')} {line.get('version','')}".strip()
                    cards.append({'title':self._sim_title(slot,line),'current':current,
                                  'proposed':'без изменений','compatibility':'—','rollback':'—',
                                  'status':'Без изменений','selectable':False,
                                  'reason':'; '.join(reasons) or 'Нет применимого обновления'})
        def apply_selected(indices):
            chosen=[updates[i] for i in indices if 0 <= i < len(updates)]
            if not chosen:return
            filtered=dict(plan,updates=chosen)
            self.start('Обновление привязок',lambda:self.engine.update_binding_apply(filtered),
                       self.action_result,mode='write',invalidate=True)
        self.confirm_sim_cards('Обновить привязки',
            'Выберите SIM для обновления. Обновление выполняется на ваш страх и риск. Подписанный пакет для отката будет подготовлен до отправки.',
            cards,lambda ok:None,on_confirm=apply_selected,
            transcript='\n'.join('⚠ '+text for text in (plan.get('warnings') or [])))

    def rollback_bindings(self):
        if self.busy or not self.view:return
        self.start('Проверка пакета восстановления',self.engine.rollback_binding_plan,self.show_rollback_plan,mode='check')

    def show_rollback_plan(self,plan):
        blockers=plan.get('blockers') or []
        updates=plan.get('updates') or []
        no_rollback=plan.get('no_rollback') or []
        if not updates:
            if blockers:
                details='Откат заблокирован:\n'+'\n'.join(blockers+no_rollback)
                self.set_operation_state('error','Откат заблокирован · см. журнал')
                self.show_result(details)
                return
            if no_rollback:
                self.set_operation_state('success','Откат не требуется: профиль восстановления уже активен')
                self.show_result('Откат не требуется.\n'+'\n'.join(no_rollback))
                return
            self.set_operation_state('cancelled','Откат недоступен: нет сохранённого пакета')
            return
        cards=[]
        for index,item in enumerate(updates):
            line=item.get('line') or {};profile=item.get('profile') or {}
            cards.append({'title':self._sim_title(item.get('slot'),line),
                          'current':f"{str(line.get('bundle_identifier','')).removeprefix('com.apple.')} {line.get('bundle_version','')}",
                          'proposed':str(profile.get('label') or profile.get('version','')),
                          'compatibility':'точный сохранённый пакет','rollback':'восстановление без повторного сброса' if item.get('resume_reset') else 'RESET + восстановление',
                          'status':'Сброс подтверждён; можно продолжить' if item.get('resume_reset') else 'Можно откатить независимо','selectable':True,
                          'update_index':index,'details':['Подтверждённый RESET уже выполнен; точная установка recovery bundle' if item.get('resume_reset') else 'RESET, затем точная установка recovery bundle']})
        # A blocked or already-restored SIM must not prevent the other SIM's
        # rollback: show it as an unselectable card with its reason.
        for text in blockers+no_rollback:
            for n,slot in enumerate(SLOTS,1):
                if not str(text).startswith(f'SIM {n}'):continue
                line=(self.view or {}).get('lines',{}).get(slot) or {}
                cards.append({'title':self._sim_title(slot,line),
                              'current':f"{str(line.get('profile','')).strip()} {str(line.get('version','')).strip()}".strip() or '—',
                              'proposed':'без изменений','compatibility':'—','rollback':'—',
                              'status':'Не участвует в откате','selectable':False,'reason':str(text)})
        def apply_selected(indices):
            chosen=[updates[i] for i in indices if 0<=i<len(updates)]
            if not chosen:return
            filtered=dict(plan,updates=chosen)
            self.start('Продолжение отката' if all(i.get('resume_reset') for i in chosen) else 'Откат обновления',lambda:self.engine.rollback_binding_apply(filtered),
                       self.action_result,mode='write',invalidate=True)
        if all(i.get('resume_reset') for i in updates):
            description='Сброс уже подтверждён. Будут восстановлены сохранённые пакеты без повторного RESET; потребуется одна перезагрузка iPhone.'
        elif any(i.get('resume_reset') for i in updates):
            description='Для SIM с подтверждённым сбросом повторный RESET не нужен. При выборе остальных SIM — до двух перезагрузок iPhone.'
        else:
            description='Будет выполнен RESET и восстановление точного предыдущего пакета. При успешном откате — две перезагрузки iPhone. Откат не отключает downgrade guard.'
        self.confirm_sim_cards('Откатить обновление',
            description,
            cards,lambda ok:None,on_confirm=apply_selected)

    def bind_packages(self):
        choices=self.selected_choices()
        if choices and not self.busy and self.view.get('catalog_ready',True):self.start('Привязка пакетов',lambda:self.engine.bind(choices),self.action_result,mode='write',invalidate=True)
    def run_action(self,name):
        opts,_,_=self.actions[name];slots=[s for s in SLOTS if opts[s].get() and self.view and self.view['lines'].get(s,{}).get('usable')]
        if name=='RESET' and slots and self.view.get('catalog_ready',True):self.start('Сброс привязок',lambda:self.engine.reset(slots),self.action_result,mode='write',invalidate=True)
    def dismiss_result(self):
        self.result_message.set('')
    def show_result(self,message):
        raw=self.engine.core.scrub(str(message));self.result_message.set(raw)
        self.log.append(self.timestamp(raw));self.update_log()
    def action_result(self,result):
        state={'verified':'success','unchanged':'success','cancelled':'cancelled'}.get(result.status,'error')
        self.set_operation_state(state,result.message.splitlines()[0][:160]+(' · см. журнал' if state=='error' else ''))
        self.show_result(result.message)
    def model_changed(self,*args):
        self.board_var.set(self.models.get(self.model_var.get(),''));self.firmware_map={};self.firmware_var.set('');self.firmware_combo.configure(values=[]);self.update_controls()
    def load_firmwares(self):
        model=self.model_var.get().strip()
        if model not in self.models:return
        def show(records):
            if self.model_var.get().strip()!=model:return
            self.firmware_map={f"{x['version']} ({x['build']})":x for x in records};self.firmware_combo.configure(values=list(self.firmware_map));self.firmware_var.set(next(iter(self.firmware_map),''))
            if not records:self.notice('iOS','Нет доступных точных записей IPSW для этой модели.')
        self.start('Получение списка iOS',lambda:self.engine.firmware_list(model),show)
    def use_current_device(self):
        if not self.view:return
        d=self.view['device']
        if self.models.get(d['product'],'').casefold()!=d['hardware'].casefold():
            self.notice('Модель','Плата подключённого iPhone не совпадает с каталогом моделей.');return
        self.model_var.set(d['product']);self.board_var.set(d['hardware']);key=f"{d['version']} ({d['build']})";self.firmware_map={key:{'version':d['version'],'build':d['build'],'device':d['product']}};self.firmware_combo.configure(values=[key]);self.firmware_var.set(key)
    def firmware_changed(self,*args):
        if hasattr(self,'target_cache_text'):
            if hasattr(self,'target_counts'):self.show_target_cache(None)
            self.target_cache_text.set('Кеш выбранной прошивки не проверен')
            self.progress.configure(value=0);self.progress_text.set('Не запущена')
        self.update_controls()
    def selected_target(self):
        record=self.firmware_map.get(self.firmware_var.get());model=self.model_var.get().strip();board=self.board_var.get().strip()
        if not record or record['device']!=model or not board or self.busy:return None
        import re
        version=re.match(r'^\d+(?:\.\d+)*',str(record['version']))
        if not version:return
        target={'product':model,'hardware':board,'build':record['build'],'version':version.group(0)}
        self.engine.validate_target(target)
        return target
    def download(self):
        try:target=self.selected_target()
        except Exception as exc:self.notice('Загрузка',str(exc));return
        if not target:return
        model,board=target['product'],target['hardware']
        self.show_target_cache(None);self.target_cache_text.set('Кеш выбранной прошивки не проверен');self.progress.configure(value=0)
        def reply(ok):
            if ok:
                self.download_started=time.monotonic();self.progress_text.set('Подготовка индекса точной прошивки…')
                self.start('Загрузка пакетов',lambda:self.engine.download(target,self.cancel.is_set,lambda *v:self.events.put(('progress',v))),self.download_result,mode='download',invalidate=True)
        self.confirm_inline('Скачать пакеты','Загрузить и проверить пакеты выбранной прошивки? Телефон не изменяется.',f"{model} · {board}\niOS {target['version']} ({target['build']})",reply)
    def cancel_download(self):
        if self.mode=='download':self.cancel.set();self.progress_text.set('Отмена запрошена; завершается текущий пакет…')
    def download_result(self,result):
        state='Отменено' if result['canceled'] else ('Завершено с ошибками' if result['failed'] else 'Завершено');self.progress_text.set(f"{state}: проверено {result['ok']} / {result['total']}, ошибок {result['failed']}")
        visual='cancelled' if result['canceled'] else ('error' if result['failed'] else 'success')
        detail={'cancelled':'Отменено','error':'Ошибка','success':'Готово'}[visual]+' · Загрузка пакетов'
        if visual=='error' and getattr(self,'last_error_text',''):
            detail += ': '+self.last_error_text
        self.set_operation_state(visual,detail)
        self.show_target_cache(result['cache_summary'])
    def show_target_cache(self,summary):
        for key,value in self.target_counts.items():value.set(str(summary[key]) if summary is not None else '—')
        self.target_cache_text.set(self.format_cache(summary))

    @staticmethod
    def format_cache(summary):
        if summary is None:return 'Нет индекса точной прошивки; количество пакетов неизвестно.'
        return f"Всего в динамическом каталоге: {summary['total']} · проверено в кеше: {summary['cached']} · не загружено: {summary['missing']} · ошибок: {summary['errors']}"
    def check_target_cache(self):
        try:target=self.selected_target()
        except Exception as exc:self.notice('Кеш',str(exc));return
        if target:
            def show(summary):
                self.show_target_cache(summary)
                if summary is None:
                    self.set_operation_state('error','Ошибка · проверка кеша: нет индекса прошивки')
                elif int(summary.get('errors',0))>0:
                    self.set_operation_state('error',f"Ошибка · проверка кеша: {summary['errors']} пакетов")
                else:
                    self.set_operation_state('success','Готово · проверка кеша')
            self.start('Проверка кеша выбранной прошивки',lambda:self.engine.cached_target_summary(target),show)
    def clear_cache(self):
        if self.busy or self.pending_confirm is not None:return
        def reply(ok):
            if ok:
                self.firmware_changed()
                self.start('Очистка кеша',self.engine.clear_cache,self.cache_clear_result,mode='cache',invalidate=True)
        self.confirm_inline('Очистить кеш пакетов','Удалить скачанные полные пакеты? Данные восстановления сохраняются.','Кеш пакетов',reply)
    def cache_clear_result(self,result):
        self.action_result(result)
        if result.status=='verified':self.render_cache_inventory([])
    def update_cache_summary(self):
        if not hasattr(self,'cache_summary'):return
        if not self.view:self.cache_summary.configure(text='iPhone не подключён · кеш доступен независимо от устройства.');return
        d=self.view['device'];self.cache_summary.configure(text=f"Подключённый iPhone · {d['product']} · {d['build']}: "+self.format_cache(self.view.get('cache_summary')))
    @staticmethod
    def _compact_log(entries):
        import re
        return re.sub(r'(?m)^\[\d{4}-\d{2}-\d{2} (\d{2}:\d{2}:\d{2})\] ',r'\1  ',Window._user_text(''.join(entries)))

    def update_log(self):
        entries=self.log[-2000:]
        live=getattr(self,'live_log',None)
        if live is not None:
            previous=getattr(self,'_live_entries',[])
            if entries!=previous:
                follow=getattr(live,'_cs_follow',True) and not getattr(live,'_cs_scrolling',False)
                anchor=None if follow else self._journal_char_anchor(live)
                keep=self._journal_overlap(previous,entries)
                removed=len(previous)-keep if keep else len(previous)
                live.configure(state='normal')
                if keep:
                    if removed:
                        deleted=self._compact_log(previous[:removed])
                        live.delete('1.0',f'1.0 + {len(deleted)} chars')
                    if keep<len(entries):live.insert('end',self._compact_log(entries[keep:]))
                else:
                    live.delete('1.0','end');live.insert('end',self._compact_log(entries));removed=0
                    if anchor is not None:anchor=(0,0)
                live.configure(state='disabled');self._live_entries=list(entries)
                if follow:self._journal_follow(live)
                elif anchor is not None:
                    chars,offset=anchor
                    if removed:chars=self._journal_adjust_anchor(chars,0,len(self._compact_log(previous[:removed])))
                    self._journal_restore_anchor(live,(chars,offset))
        page=getattr(self,'log_text',None)
        if page is not None and self.current_page=='Журнал операций':
            saved=getattr(self,'saved_log_text','')
            prefix=saved+'\n\nТекущая сессия:\n' if saved else ''
            entries_full=list(self.log)
            previous=getattr(self,'_log_text_entries',[])
            follow=getattr(page,'_cs_follow',True) and not getattr(page,'_cs_scrolling',False)
            anchor=None if follow else self._journal_char_anchor(page)
            page.configure(state='normal')
            removed=0
            if getattr(self,'_log_text_prefix',None)!=prefix:
                page.delete('1.0','end');page.insert('1.0',prefix+''.join(entries_full))
                if anchor is not None:anchor=(0,0)
            else:
                keep=self._journal_overlap(previous,entries_full)
                if keep:
                    removed=len(previous)-keep
                    if removed:
                        deleted=''.join(previous[:removed]);start=len(prefix)
                        page.delete(f'1.0 + {start} chars',f'1.0 + {start+len(deleted)} chars')
                    if keep<len(entries_full):page.insert('end',''.join(entries_full[keep:]))
                else:
                    page.delete('1.0','end');page.insert('1.0',prefix+''.join(entries_full))
                    if anchor is not None:
                        chars,offset=anchor
                        anchor=(chars if chars<len(prefix) else len(prefix),offset)
            page.configure(state='disabled')
            self._log_text_entries=entries_full;self._log_text_prefix=prefix
            self._log_text_value=prefix+''.join(entries_full)
            if follow:self._journal_follow(page)
            elif anchor is not None:
                chars,offset=anchor
                if removed:chars=self._journal_adjust_anchor(chars,len(prefix),len(''.join(previous[:removed])))
                self._journal_restore_anchor(page,(chars,offset))

    def read_log(self):
        def work():
            path=self.engine.core.log_path()
            if not path.is_file():return 'Сохранённый журнал отсутствует.\n'
            with path.open('rb') as f:f.seek(max(0,path.stat().st_size-512000));return self.engine.core.scrub(f.read().decode('utf-8','replace'))
        def show_saved(text):
            self.saved_log_text=text;self.update_log()
        self.start('Чтение журнала',work,show_saved)
    def _refresh_system_theme(self, *, force=False):
        if self.theme_mode!='system' or self._closing or self.busy or self.pending_confirm is not None:
            return
        now=time.monotonic()
        if not force and (self._theme_probe_pending or now < self._next_theme_probe):
            return
        self._next_theme_probe=now+3
        self._theme_probe_epoch+=1
        if force:
            self._theme_probe_pending=False
            resolved=system_theme()
            if resolved!=self.theme.get():
                self.theme.set(resolved);self.configure_style()
            return
        # No OS command or Tk call in the GUI event pump. The bounded probe
        # captures only a queue and epoch, not the Window being destroyed.
        events, epoch = self.events, self._theme_probe_epoch
        self._theme_probe_pending=True
        def probe():
            try:resolved=system_theme()
            except Exception:resolved=None
            events.put(('system_theme',(epoch,resolved)))
        threading.Thread(target=probe,daemon=True,name='carrier-theme-probe').start()

    def _store_settings(self, data):
        try:
            write_settings(self.settings_path, data)
        except (TypeError, OverflowError):
            # A legacy value plistlib cannot encode must not block the theme.
            write_settings(self.settings_path, plist_safe_settings(data))

    def save_settings(self):
        try:n=max(8,min(self.max_font,int(self.font_size.get())))
        except (ValueError,tk.TclError):n=11
        selected=next((key for key,label in self.theme_labels.items() if label==self.theme_choice.get()),self.theme_mode)
        self.theme_mode=selected;self.theme_choice.set(self.theme_labels[selected])
        self._theme_probe_epoch+=1;self._theme_probe_pending=False
        self.theme.set(system_theme() if selected=='system' else selected)
        self._next_theme_probe=time.monotonic()+3
        self.font_size.set(n);self.configure_style()
        if self.settings_path is not None:
            try:
                try:data=read_settings(self.settings_path)
                except FileNotFoundError:data={}
            except (OSError,ValueError,TypeError) as exc:
                # Never replace settings that could not be read.
                self.notice('Настройки','сохранённые настройки не прочитаны; выбор не сохранён: '+str(exc))
                return
            if not isinstance(data,dict):data={}
            data.update({'settings_schema':SETTINGS_SCHEMA,'theme':selected,'font':n})
            try:self._store_settings(data)
            except (OSError,TypeError,ValueError,OverflowError) as exc:self.notice('Настройки',str(exc))
    def _interactive_widgets(self):
        classes=('TButton','TEntry','TCombobox','TSpinbox','TCheckbutton','Button','Entry','Combobox','Spinbox','Checkbutton')
        def walk(w):
            for child in w.winfo_children():
                yield child
                yield from walk(child)
        for w in walk(self.root):
            if not w.winfo_exists():continue
            try:cls=w.winfo_class()
            except tk.TclError:continue
            if cls not in classes:continue
            if self.confirm_frame is not None:
                parent=w
                inside=False
                while parent is not None:
                    if parent is self.confirm_frame:inside=True;break
                    parent=parent.master
                if inside:continue
            if w is getattr(self,'cancel_button',None):continue
            if w in getattr(self,'nav',{}).values():continue
            yield w

    def _block_visual_controls(self):
        if self._blocked_states is not None:return
        states={}
        for w in self._interactive_widgets():
            try:
                state=str(w.cget('state'))
                style=str(w.cget('style')) if w.winfo_class()=='TButton' else None
            except tk.TclError:continue
            states[w]=(state,style)
            try:
                if style is not None:
                    if w in self.nav.values() or style in ('Active.Nav.TButton','Primary.TButton','Danger.TButton'):
                        w.configure(style='TButton')
                w.configure(state='disabled')
            except tk.TclError:pass
        self._blocked_states=states

    def _unblock_visual_controls(self):
        if self._blocked_states is None:return
        for w,(state,style) in self._blocked_states.items():
            try:
                if w.winfo_exists():
                    if style is not None:w.configure(style=style)
                    w.configure(state=state)
            except tk.TclError:pass
        self._blocked_states=None; self.confirm_requires_device=True; self.device_photo_cache={}

    def _set_state(self,widget,state):
        try:
            if widget.winfo_exists() and str(widget.cget('state'))!=state:
                widget.configure(state=state)
        except tk.TclError:pass

    def _set_style(self,widget,style):
        try:
            if widget.winfo_exists() and str(widget.cget('style'))!=style:
                widget.configure(style=style)
        except tk.TclError:pass

    def update_controls(self):
        if not hasattr(self,'bind_button'):return
        blocked=self.busy or self.pending_confirm is not None
        nav_blocked=self.pending_confirm is not None or (self.busy and self.mode=='write')
        if not blocked:self._unblock_visual_controls()
        nav_state='disabled' if nav_blocked else 'normal'
        for b in self.nav.values():self._set_state(b,nav_state)
        combos=(getattr(self,'firmware_combo',None),getattr(self,'model_combo',None),getattr(self,'board_combo',None))
        for w in self.controls:
            self._set_state(w,'disabled' if blocked else ('readonly' if w in combos else 'normal'))
        ready=bool(not blocked and self.view and self.view.get('catalog_ready',True))
        for slot,w in self.plan_boxes.items():
            self._set_state(w,'readonly' if ready and self.view['lines'].get(slot,{}).get('usable') else 'disabled')
        self._set_state(self.bind_button,'normal' if ready and self.selected_choices() else 'disabled')
        for i,slot in enumerate(SLOTS,1):
            self._set_state(self.slot_buttons[f'SIM {i}'],
                            'disabled' if blocked or not (self.view and self.view['lines'].get(slot)) else 'normal')
        current_slot='kOne' if self.filter_slot.get()=='SIM 1' else 'kTwo'
        self._set_state(self.assign_button,
                        'normal' if ready and self.view['lines'].get(current_slot,{}).get('usable') else 'disabled')
        for opts,checks,b in getattr(self,'actions',{}).values():
            for slot,w in checks.items():
                enabled=bool(ready and self.view['lines'].get(slot,{}).get('usable'))
                self._set_state(w,'normal' if enabled else 'disabled')
                selected=bool(enabled and opts[slot].get())
                self.reset_cards[slot].set_outline('blue' if selected else None)
                self._set_style(w,'FieldPrimary.TButton' if selected else 'Field.TButton')
                self._set_style(self.reset_labels[slot],'Selected.Reset.TLabel' if selected else 'Reset.TLabel')
            self._set_state(b,'normal' if ready and any(opts[s].get() and self.view['lines'].get(s,{}).get('usable') for s in SLOTS) else 'disabled')
        if hasattr(self,'delete_cache_button'):
            selection=self.cache_tree.selection() if hasattr(self,'cache_tree') else ()
            self._set_state(self.delete_cache_button,
                            'normal' if not blocked and len(selection)==1 and selection[0] in self.cache_rows else 'disabled')
        if hasattr(self,'download_button'):
            downloading=self.busy and self.mode=='download'
            self._set_state(self.download_button,
                            'normal' if not blocked and self.firmware_var.get() in self.firmware_map else 'disabled')
            self._set_state(self.cancel_button,'normal' if downloading else 'disabled')
            if downloading:
                if int(self.progress_slot.cget('width'))!=160:self.progress_slot.configure(width=160)
                if not self.progress.winfo_manager():self.progress.pack(fill='x',expand=True,padx=(8,0))
            else:
                if self.progress.winfo_manager():self.progress.pack_forget()
                if int(self.progress_slot.cget('width'))!=1:self.progress_slot.configure(width=1)
            try:self._fit_progress()
            except (AttributeError,tk.TclError):pass
        if blocked:self._block_visual_controls()

    def _cancel_timer(self,name):
        token=getattr(self,name,None)
        setattr(self,name,None)
        if token:
            try:self.root.after_cancel(token)
            except tk.TclError:pass

    def stop_timers(self,event=None):
        # After _destroy_with_cleanup swaps __dict__, 'root' is intentionally
        # gone. A late WM_DELETE/timer/bench teardown must still be a no-op
        # instead of an AttributeError escaping from the close path.
        root=getattr(self,'root',None)
        if event is not None and root is not None and event.widget is not root:return
        if getattr(self,'_closing',False):return
        self._closing=True
        for attr in ('_page_scroll_job','_page_scroll_correction',
                     '_all_pages_job','_all_pages_correction','_status_fit_job'):
            job=getattr(self,attr,None)
            if job is not None:
                try:self.root.after_cancel(job)
                except tk.TclError:pass
                setattr(self,attr,None)
        for job in getattr(self,'_height_jobs',{}).values():
            try:self.root.after_cancel(job)
            except tk.TclError:pass
        self._height_jobs.clear();self._height_retries.clear()
        for job in getattr(self,'_scrollbar_jobs',{}).values():
            try:self.root.after_cancel(job)
            except tk.TclError:pass
        self._scrollbar_jobs.clear();self._scrollbar_visibility.clear()
        job=getattr(self,'_panel_job',None)
        if job is not None:
            try:self.root.after_cancel(job)
            except tk.TclError:pass
            self._panel_job=None
        self._panel_dirty.clear()
        job=getattr(self,'_heading_refresh_job',None)
        if job is not None:
            try:self.root.after_cancel(job)
            except tk.TclError:pass
            self._heading_refresh_job=None
        try:
            if getattr(self.root,'_cs_panel_owner',None) is self:
                del self.root._cs_panel_owner
        except (AttributeError,tk.TclError):
            pass
        if getattr(self,'_status_trace',None) is not None:
            self.status.trace_remove('write',self._status_trace);self._status_trace=None
        for var,token in self._ui_traces:
            try:var.trace_remove('write',token)
            except tk.TclError:pass
        self._ui_traces.clear()
        if self.confirm_reply is not None:
            reply=self.confirm_reply;self.confirm_reply=None;self.pending_confirm=None;reply(False)
        # A worker may have queued its confirmation before shutdown but the
        # drain has not displayed it yet; answer it so the non-daemon worker
        # cannot stay blocked forever after the window is destroyed.
        while True:
            try:kind,data=self.events.get_nowait()
            except queue.Empty:break
            if kind=='ask':
                _,_,done,answer=data
                if not done.is_set():answer.append(False);done.set()
        for name in ('drain_timer','usb_timer'):
            self._cancel_timer(name)

    def _abort_confirmation(self):
        overlay=getattr(self,'confirm_overlay',None)
        frame=getattr(self,'confirm_frame',None)
        escape=getattr(self,'_confirm_escape_id',None)
        if escape is not None:
            try:self.root.unbind('<Escape>',escape)
            except tk.TclError:pass
        self._confirm_escape_id=None
        self.pending_confirm=None;self.confirm_reply=None;self.confirm_frame=None;self.confirm_overlay=None
        if overlay is not None:
            try:self._destroy_confirmation(overlay)
            except Exception:pass
        elif frame is not None:
            try:self._destroy_confirmation(frame)
            except Exception:pass
        try:
            self._restore_footer()
            self._display_page(self.current_page)
            self._restore_focus()
        except Exception:pass

    def _destroy_with_cleanup(self):
        if getattr(self,'_destroyed',False):
            return None
        self.stop_timers()
        try:
            return self._destroy_root()
        except tk.TclError:
            return None
        finally:
            # Tcl callbacks and variables keep bound methods of this window in
            # the C interpreter's command registry.  Releasing the Python-side
            # graph after the interpreter is gone lets repeated create/destroy
            # cycles free both Python and Tk memory.
            # Swap the whole dictionary atomically.  A clear() followed by
            # restoring worker fields leaves a window in which a delayed
            # worker can observe a Window without engine/events.
            self.__dict__ = {
                'events': self.events,
                'engine': self.engine,
                'cancel': self.cancel,
                '_closing': True,
                '_destroyed': True,
                'busy': False,
                'pending_confirm': None,
                'confirm_reply': None,
            }
            # Finalize the released Tk variables/photos on the main thread:
            # a worker-thread collection would call Tcl from the wrong thread
            # and print "main thread is not in main loop" background errors.
            gc.collect()

    def close(self):
        if getattr(self,'_destroyed',False):
            return
        if self.pending_confirm is not None:
            self.pending_confirm(False);return
        if self.busy:
            self.notice('Операция выполняется','Закрытие заблокировано до завершения операции. Не отключайте iPhone.');return
        self.stop_timers(type('Event',(),{'widget':self.root})())
        self.root.destroy()


def _profile_ui(no_device=False):
    import json, statistics
    root=tk.Tk();root.withdraw();start=time.perf_counter()
    engine=Engine();app=Window(root,engine,autoload=False);build_ms=(time.perf_counter()-start)*1000
    root.deiconify();root.update()
    view=None;refresh_ms=None;set_view_ms=None;sets=[]
    if not no_device:
        start=time.perf_counter()
        try:view=engine.refresh()
        except Exception as exc:view=None;print('PROFILE refresh_error',type(exc).__name__)
        refresh_ms=(time.perf_counter()-start)*1000 if view is not None else None
        if view is not None:
            start=time.perf_counter();app.set_view(view);root.update();set_view_ms=(time.perf_counter()-start)*1000
            for _ in range(10):
                start=time.perf_counter();app.set_view(view);root.update();sets.append((time.perf_counter()-start)*1000)
    def measure_tabs():
        result={}
        for name in app.pages:
            start=time.perf_counter();app.show_page(name);root.update();result[name]=(time.perf_counter()-start)*1000
        return result
    tabs=measure_tabs();tabs_second=measure_tabs()
    app.show_page('Журнал операций')
    for i in range(1000):app.events.put(('log',f'[{i}] profile line\n'))
    start=time.perf_counter();batches=0
    while True:
        batches+=1
        app.drain()
        if app.events.empty():break
    root.update();log_ms=(time.perf_counter()-start)*1000
    payload={'build_ms':build_ms,'refresh_ms':refresh_ms,'rows':len(view.get('rows',[])) if view else 0,
             'set_view_ms':set_view_ms,'set_view_median_ms':statistics.median(sets) if sets else None,
             'tabs_ms':tabs,'tabs_ms_second':tabs_second,'drain_1000_logs_ms':log_ms,
             'drain_batches':batches,'drain_processed':len(app.log)}
    print('PROFILE_UI',json.dumps(payload,sort_keys=True))
    root.destroy();return 0


def _scroll_self_test():
    """Exercise real Tk 9 TouchpadScroll events with natural content."""
    from tkinter import ttk
    root=tk.Tk();root.withdraw();engine=Engine();app=Window(root,engine,autoload=False)
    root.geometry('1200x800');root.deiconify();root.update()
    tall=ttk.Frame(app.pages['Пакеты'],height=2500);tall.pack(fill='x')
    wide=ttk.Frame(app.pages['Пакеты'],height=20,width=4000);wide.pack(fill='x')
    app._sync_page_scroll();root.update()
    def packed(dx,dy):
        return ((int(dx)&0xffff)<<16)|(int(dy)&0xffff)
    y0=app.host_canvas.yview();x0=app.host_canvas.xview()
    app.host_canvas.event_generate('<TouchpadScroll>',delta=packed(0,-120));root.update()
    if app.host_canvas.yview()==y0:raise RuntimeError('TouchpadScroll page vertical did not move')
    app.host_canvas.event_generate('<TouchpadScroll>',delta=packed(-120,0));root.update()
    if app.host_canvas.xview()==x0:raise RuntimeError('TouchpadScroll page horizontal did not move')
    if app.host_scroll.get()==(0.0,1.0) and app.host_hscroll.get()==(0.0,1.0):
        raise RuntimeError('scrollbar positions were not updated')
    # Natural device overflow: add content to the device frame, not a fake region.
    app.log.extend(app.timestamp(f'Событие {i}') for i in range(100));app.update_log();root.update();app.live_log.yview_moveto(0)
    d0=app.live_log.yview();app.live_log.event_generate('<TouchpadScroll>',delta=packed(0,-120));root.update()
    if app.live_log.yview()==d0:raise RuntimeError('TouchpadScroll live journal did not move')
    app._key_scroll(2);root.update()
    print('SCROLL_SELF_TEST PASS')
    root.destroy();return 0


def _font_report():
    """Report the real font system of this process (used by acceptance)."""
    from tkinter import font as tkfont
    root=tk.Tk();root.withdraw()
    try:
        sample='Очень длинное сообщение о проверке пакета '*30
        default=tkfont.nametofont('TkDefaultFont',root=root)
        requested=tkfont.Font(root=root,family=default.actual('family'),size=11,weight='bold')
        measure=lambda text:sum(default.measure(text[i:i+64]) for i in range(0,len(text),64))
        libraries=sorted({line.split()[-1] for line in open('/proc/self/maps',encoding='utf-8',errors='replace') if 'libtcl' in line}) if sys.platform=='linux' else []
        print('FONT_REPORT',json.dumps({'patchlevel':str(root.tk.call('info','patchlevel')),
            'fontsystem':str(root.tk.eval('::tk::pkgconfig get fontsystem')),
            'default_family':str(default.actual('family')),
            'families':sorted(str(x) for x in root.tk.call('font','families'))[:20],
            'requested':{key:requested.actual(key) for key in ('family','size','weight')},
            'measure':measure(sample),'measure_chars':len(sample),'libraries':libraries},ensure_ascii=False,sort_keys=True))
    finally:
        root.destroy()
    return 0


def _capture_ui(directory,no_device=False):
    import subprocess
    from pathlib import Path
    out=Path(directory);out.mkdir(parents=True,exist_ok=True)
    root=tk.Tk();root.withdraw();engine=Engine();app=Window(root,engine,autoload=False)
    if not no_device:
        try:
            view=engine.refresh();app.set_view(view)
        except Exception as exc:
            print('CAPTURE refresh_error',type(exc).__name__)
    root.geometry('1340x860+40+40');root.deiconify()
    root.attributes('-topmost',True);root.lift();root.focus_force();root.update()
    def shot(name):
        root.lift()
        root.update_idletasks();root.update()
        import time
        if __import__('os').environ.get('CS_EXTERNAL_CAPTURE')=='1':
            state_file=out/'_capture-state.txt'
            state_file.write_text(name,encoding='utf-8')
            # Wait for the external window-id capture to acknowledge. This
            # avoids racing the page/theme redraw during visual acceptance.
            import os
            deadline=time.monotonic()+15
            while state_file.exists() and os.environ.get('CS_EXTERNAL_CAPTURE')=='1' and time.monotonic()<deadline:
                time.sleep(0.03);root.update()
            return out/f'{name}.png'
        time.sleep(0.25);root.update()
        x,y=root.winfo_rootx(),root.winfo_rooty();w,h=root.winfo_width(),root.winfo_height()
        target=out/f'{name}.png'
        subprocess.run(['screencapture','-x','-R',f'{x},{y},{w},{h}',str(target)],
                       check=False,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        return target
    pages=list(app.pages)
    for theme in ('dark','light'):
        app.theme.set(theme);app.configure_style();root.update()
        for i,name in enumerate(pages,1):
            app.show_page(name);root.update()
            shot(f'{theme}-{i:02d}-{list(app.pages).index(name)+1:02d}')
    app.theme.set('dark');app.configure_style();app.show_page('Пакеты');root.update()
    for state,label in (('waiting','Ожидание подтверждения'),('running','Выполняется операция'),('success','Готово'),('error','Ошибка операции')):
        app.set_operation_state(state,label);app.update_controls();root.update()
        shot(f'dark-state-{state}')
    app.set_operation_state('', '');root.focus_force();app.nav['Пакеты'].focus_set();root.update()
    shot('dark-focus-nav')
    focus_button=next((w for w in app.controls if isinstance(w,ttk.Button)),None)
    if focus_button is not None:
        root.focus_force();focus_button.focus_set();root.update();shot('dark-focus-button')
        for state in ('active','pressed','disabled'):
            try:
                focus_button.state([state]);root.update();shot(f'dark-button-{state}')
            finally:
                try:focus_button.state([f'!{state}'])
                except Exception:pass
    for theme in ('dark','light'):
        app.theme.set(theme);app.configure_style();app.show_page('Пакеты');root.update()
        for width,height in ((1200,780),(1600,1000)):
            root.geometry(f'{width}x{height}+40+40');root.update();shot(f'{theme}-size-{width}x{height}')
    app.theme.set('dark');app.configure_style()
    for size in (8,min(18,app.max_font)):
        app.font_size.set(size);app.configure_style();app.show_page('Пакеты');root.update()
        if size>=17:root.geometry('1600x1215+20+20');root.update()
        shot(f'dark-font-{size}')
    root.destroy();return 0


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--self-test',action='store_true');parser.add_argument('--profile-ui',action='store_true');parser.add_argument('--no-device',action='store_true');parser.add_argument('--no-device-window',action='store_true');parser.add_argument('--capture-ui',metavar='DIR');parser.add_argument('--scroll-test',action='store_true');parser.add_argument('--font-report',action='store_true');args=parser.parse_args()
    if args.font_report:return _font_report()
    if args.scroll_test:return _scroll_self_test()
    if args.capture_ui:return _capture_ui(args.capture_ui,args.no_device)
    if args.profile_ui:return _profile_ui(args.no_device)
    if args.self_test:
        import pyhpke, pyfsapfs
        from carrier_cdn import ipsw
        if ipsw.CipherSuite is None or not callable(getattr(pyfsapfs,'open_file_object',None)):
            raise RuntimeError('IPSW/AEA/APFS dependencies missing from runtime')
        if sys.platform!='darwin':
            import lzfse
            if not any(callable(getattr(lzfse,n,None)) for n in ('decompress','decode')):
                raise RuntimeError('LZFSE decoder missing from runtime')
    root=tk.Tk();root.withdraw()
    try:
        engine=Engine()
        app=Window(root,engine,autoload=not (args.self_test or args.no_device_window))
        if args.self_test:
            if sys.platform == "darwin":
                verify_macos_tk(root)
                # Tcl modules must resolve inside the bundle (msgcat is used by
                # clock and by Tk's own dialogs); no external package path may
                # be needed.
                root.tk.eval('package require msgcat')
                root.tk.eval('clock format 0')
                if getattr(sys, "frozen", False):
                    from pathlib import Path
                    verify_frozen_macos_tk(Path(sys.executable).resolve().parents[2])
            root.update_idletasks();root.update();root.destroy();return 0
        root.deiconify();root.mainloop();return 0
    except Exception as exc:
        if args.self_test:raise
        # Even startup failure is rendered in the main window.
        for child in root.winfo_children():child.destroy()
        root.title(WINDOW_TITLE);root.geometry('680x320')
        f=ttk.Frame(root,padding=18);f.pack(fill='both',expand=True)
        ttk.Label(f,text='Не удалось запустить CarrierSelector').pack(anchor='w',pady=8)
        ttk.Label(f,text=str(exc),wraplength=620,justify='left').pack(fill='x',anchor='w',pady=8)
        ttk.Button(f,text='Закрыть',command=root.destroy).pack(anchor='e',pady=8)
        root.deiconify();root.mainloop();return 2

if __name__=='__main__':raise SystemExit(main())
