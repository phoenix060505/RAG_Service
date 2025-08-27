import tkinter as tk
import ttkbootstrap as ttk
from ttkbootstrap.constants import *

def create_log_tab(app, notebook):
    log_frame = ttk.Frame(notebook, padding=5)
    notebook.add(log_frame, text="📝 系统日志")

    tree_container = ttk.Frame(log_frame)
    tree_container.pack(fill=BOTH, expand=True)

    app.log_tree = ttk.Treeview(
        tree_container, columns=("time", "level", "message"),
        show="headings", bootstyle="primary"
    )
    
    vsb = ttk.Scrollbar(tree_container, orient="vertical", command=app.log_tree.yview)
    hsb = ttk.Scrollbar(tree_container, orient="horizontal", command=app.log_tree.xview)
    app.log_tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

    app.log_tree.heading("time", text="时间", anchor='w')
    app.log_tree.heading("level", text="级别", anchor='w')
    app.log_tree.heading("message", text="信息", anchor='w')
    
    app.log_tree.column("time", width=100, stretch=False, anchor='w')
    app.log_tree.column("level", width=80, stretch=False, anchor='w')
    app.log_tree.column("message", width=1200, stretch=False, anchor='w')

    app.log_tree.grid(row=0, column=0, sticky='nsew')
    vsb.grid(row=0, column=1, sticky='ns')
    hsb.grid(row=1, column=0, sticky='ew')

    tree_container.grid_rowconfigure(0, weight=1)
    tree_container.grid_columnconfigure(0, weight=1)

    # 右键复制菜单
    app.log_context_menu = tk.Menu(app.log_tree, tearoff=0)
    app.log_context_menu.add_command(label="复制选中行", command=app.event_handlers.copy_log_selection)
    app.log_context_menu.add_command(label="仅复制消息内容", command=app.event_handlers.copy_log_message_only)
    app.log_tree.bind("<Button-3>", app.event_handlers.show_log_context_menu)

    # 设置标签颜色
    try:
        for level, style in app.level_colors.items():
            color = app.root.style.colors.get(style)
            if color:
                app.log_tree.tag_configure(level, foreground=color)
    except Exception as e:
        print(f"[WARNING] 设置日志标签颜色失败: {e}")