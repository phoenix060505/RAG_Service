from tkinter import scrolledtext
import ttkbootstrap as ttk
from ttkbootstrap.constants import *
from ui.utils.helpers import Tooltip

def create_session_log_tab(app, notebook):
    session_frame = ttk.Frame(notebook, padding=5)
    notebook.add(session_frame, text="🗂️ 历史与日志")

    paned_window = ttk.PanedWindow(session_frame, orient=HORIZONTAL)
    paned_window.pack(fill=BOTH, expand=True, padx=5, pady=5)

    left_pane = ttk.Labelframe(paned_window, text="处理会话列表", padding=5)
    paned_window.add(left_pane, weight=1)

    list_toolbar = ttk.Frame(left_pane)
    list_toolbar.pack(fill=X, pady=(0, 5))
    
    refresh_btn = ttk.Button(list_toolbar, text="🔄 刷新列表", command=app.event_handlers.refresh_log_sessions_list, bootstyle="info-outline")
    refresh_btn.pack(side=LEFT)
    Tooltip(refresh_btn, "重新扫描并加载所有日志会话")
    
    select_all_btn = ttk.Button(list_toolbar, text="☑ 全选", command=app.event_handlers.select_all_sessions, bootstyle="secondary-outline")
    select_all_btn.pack(side=LEFT, padx=(5,0))
    Tooltip(select_all_btn, "选中所有会话")

    tree_container = ttk.Frame(left_pane)
    tree_container.pack(fill=BOTH, expand=True)
    tree_container.grid_rowconfigure(0, weight=1)
    tree_container.grid_columnconfigure(0, weight=1)

    app.session_tree = ttk.Treeview(tree_container, columns=("timestamp", "source"), show="headings", bootstyle="primary")
    app.session_vsb = ttk.Scrollbar(tree_container, orient="vertical", command=app.session_tree.yview)
    app.session_hsb = ttk.Scrollbar(tree_container, orient="horizontal", command=app.session_tree.xview)
    app.session_tree.configure(yscrollcommand=app.session_vsb.set, xscrollcommand=app.session_hsb.set)

    app.session_tree.heading("timestamp", text="处理时间")
    app.session_tree.heading("source", text="处理来源")
    app.session_tree.column("timestamp", width=150, stretch=False, anchor='w')
    app.session_tree.column("source", width=500, stretch=False, anchor='w')
    
    app.session_tree.bind("<<TreeviewSelect>>", app.event_handlers.on_log_session_select)
    app.empty_session_label = ttk.Label(tree_container, text="暂无历史记录", font=("-size 10 -slant italic"), bootstyle="secondary")

    # 右侧面板
    right_pane = ttk.Labelframe(paned_window, text="会话日志详情", padding=5)
    paned_window.add(right_pane, weight=3)
    
    content_toolbar = ttk.Frame(right_pane)
    content_toolbar.pack(fill=X, pady=(0, 5))
    
    app.selected_count_label = ttk.Label(content_toolbar, text="", font=("-size 9"), bootstyle="info")
    app.selected_count_label.pack(side=LEFT)
    
    app.delete_session_btn = ttk.Button(
        content_toolbar, text="🗑️ 删除选中", 
        command=app.event_handlers.delete_selected_sessions,
        bootstyle="danger-outline", state="disabled"
    )
    app.delete_session_btn.pack(side=RIGHT)
    Tooltip(app.delete_session_btn, "删除选中的一个或多个会话及其所有关联的缓存文件")

    app.session_log_text = scrolledtext.ScrolledText(right_pane, wrap='word', font=("Consolas", 10), relief="flat", padx=5, state='disabled')
    app.session_log_text.pack(fill=BOTH, expand=True)