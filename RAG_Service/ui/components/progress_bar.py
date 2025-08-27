# ui/components/progress_bar.py
import ttkbootstrap as ttk
from ttkbootstrap.constants import *

def create_progress_bar(app, parent):
    """创建底部进度条和控制按钮"""
    app.progress_container = ttk.Frame(parent)
    
    app.progress_bar = ttk.Progressbar(app.progress_container, mode='indeterminate', bootstyle='primary-striped')
    app.progress_bar.pack(side=LEFT, fill=X, expand=True)

    app.progress_container.pack(side=BOTTOM, fill=X, padx=10, pady=(5,5))
    app.progress_container.pack_forget()