# ui/utils/helpers.py
import tkinter as tk
import ttkbootstrap as ttk
import os
from tkinter import messagebox

try:
    from PIL import Image, ImageTk
except ImportError:
    messagebox.showerror("依赖缺失", "Pillow库未安装，图标将无法显示。\n请运行: pip install Pillow")
    Image = None
    ImageTk = None

class KnowledgeBaseError(Exception):
    """知识库相关的自定义异常。"""
    pass

class Tooltip:
    """为组件创建现代化的工具提示。"""
    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tooltip_window = None
        self.widget.bind("<Enter>", self.show_tooltip)
        self.widget.bind("<Leave>", self.hide_tooltip)

    def show_tooltip(self, event):
        x, y, _, _ = self.widget.bbox("insert")
        x += self.widget.winfo_rootx() + 25
        y += self.widget.winfo_rooty() + 25

        self.tooltip_window = tk.Toplevel(self.widget)
        self.tooltip_window.wm_overrideredirect(True)
        self.tooltip_window.wm_geometry(f"+{x}+{y}")

        label = ttk.Label(self.tooltip_window, text=self.text,
                          justify='left', background="#333", foreground="white",
                          relief='solid', borderwidth=1, padding=(8, 5),
                          font=("-size 9"))
        label.pack(ipadx=1)

    def hide_tooltip(self, event):
        if self.tooltip_window:
            self.tooltip_window.destroy()
        self.tooltip_window = None

def load_icons(app_instance):
    """加载所有图标"""
    if not ImageTk: return
    icon_map = {
        "logo": "🧠",
        "import_file": "import-file.png",
        "import_folder": "import-folder.png",
        "outline": "outline.png",
        "processed_docs": "processed-docs.png",
        "sync": "sync.png",
        "history": "history.png",
        "test_llm": "test-llm.png",
        "clear_db": "clear-db.png",
        "clear_cache": "clear-cache.png",
        "restore": "restore.png"
    }
    for name, filename in icon_map.items():
        if filename.endswith('.png'):
            try:
                path = os.path.join(app_instance.app_path, "icons", filename)
                img = Image.open(path).resize((22, 22), Image.Resampling.LANCZOS)
                app_instance.icons[name] = ImageTk.PhotoImage(img)
            except Exception as e:
                app_instance.log_message_from_thread(f"无法加载图标 {path}: {e}", "WARNING")
                app_instance.icons[name] = None
        else:
            app_instance.icons[name] = filename

def add_nav_button(app, parent, icon_name, text, command, grid_pos=None):
    """辅助函数，用于创建导航按钮"""
    icon_image = app.icons.get(icon_name)
    if icon_image:
        btn = ttk.Button(parent, image=icon_image, command=command, bootstyle="light")
    else:
        btn = ttk.Button(parent, text=text, command=command, bootstyle="light")

    if grid_pos:
        btn.grid(row=grid_pos[0], column=grid_pos[1], padx=2, pady=2, sticky='ew')
    else:
        btn.pack(pady=4, padx=0, fill=tk.X)
        
    Tooltip(btn, text)
    app.nav_buttons[icon_name] = btn