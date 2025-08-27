import tkinter as tk
from tkinter import scrolledtext
import ttkbootstrap as ttk
from ttkbootstrap.constants import *
from ui.utils.helpers import Tooltip

def create_section_editor_tab(app, notebook):
    """创建章节编辑标签页"""
    edit_frame = ttk.Frame(notebook, padding=5)
    notebook.add(edit_frame, text="✏️ 章节编辑")

    paned_window = ttk.PanedWindow(edit_frame, orient=HORIZONTAL)
    paned_window.pack(fill=BOTH, expand=True)

    # --- 左侧：导航树 ---
    left_pane = ttk.Frame(paned_window, padding=5)
    paned_window.add(left_pane, weight=1)

    left_toolbar = ttk.Frame(left_pane)
    left_toolbar.pack(fill=X, pady=(0, 5))
    
    # 【核心修改 A：重新设计左侧工具栏，集成全局搜索】
    refresh_btn = ttk.Button(left_toolbar, text="🔄", command=app.event_handlers._load_structure_for_editing, bootstyle="info-outline", width=2)
    refresh_btn.pack(side=LEFT)
    Tooltip(refresh_btn, "加载/刷新目录")
    
    app.reorganize_btn = ttk.Button(left_toolbar, text="🔢", command=app.event_handlers._reorganize_numbering_ui, bootstyle="warning-outline", width=2)
    app.reorganize_btn.pack(side=LEFT, padx=(5, 0))
    Tooltip(app.reorganize_btn, "自动重新整理所有章节的编号")

    # 全局内容搜索输入框
    app.global_search_entry = ttk.Entry(left_toolbar)
    app.global_search_entry.pack(side=LEFT, padx=(10, 5), expand=True, fill=X)
    app.global_search_entry.bind("<Return>", lambda e: app.event_handlers.search_handbook_content())
    Tooltip(app.global_search_entry, "在手册全部内容中查找，按Enter查找下一个")
    
    # 全局内容搜索按钮
    search_btn = ttk.Button(left_toolbar, text="🔍", command=app.event_handlers.search_handbook_content, bootstyle="info-outline", width=2)
    search_btn.pack(side=LEFT)
    Tooltip(search_btn, "查找下一个")

    tree_container = ttk.Frame(left_pane)
    tree_container.pack(fill=BOTH, expand=True)
    
    tree_scrollbar = ttk.Scrollbar(tree_container, orient=VERTICAL)
    tree_scrollbar.pack(side=RIGHT, fill=Y)

    app.section_tree = ttk.Treeview(tree_container, bootstyle="primary", show="tree", yscrollcommand=tree_scrollbar.set)
    app.section_tree.pack(side=LEFT, fill=BOTH, expand=True)
    tree_scrollbar.config(command=app.section_tree.yview)
    app.section_tree.heading("#0", text="手册章节", anchor='w')
    app.section_tree.bind("<<TreeviewSelect>>", app.event_handlers._on_section_select_for_editing)

    # --- 右侧：编辑器 --- (这部分保持不变)
    right_pane = ttk.Frame(paned_window, padding=5)
    paned_window.add(right_pane, weight=3)

    right_toolbar = ttk.Frame(right_pane)
    right_toolbar.pack(fill=X, pady=(0, 5))

    app.add_section_btn = ttk.Button(right_toolbar, text="➕ 添加子章节", command=app.event_handlers._add_child_section, bootstyle="primary", state="disabled")
    app.add_section_btn.pack(side=LEFT, padx=(0, 5))
    app.rename_section_btn = ttk.Button(right_toolbar, text="✏️ 重命名", command=app.event_handlers._rename_selected_section, bootstyle="secondary", state="disabled")
    app.rename_section_btn.pack(side=LEFT, padx=(0, 5))
    app.delete_section_btn = ttk.Button(right_toolbar, text="🗑️ 删除章节", command=app.event_handlers._delete_selected_section, bootstyle="danger", state="disabled")
    app.delete_section_btn.pack(side=LEFT, padx=(0, 5))
    app.save_section_btn = ttk.Button(right_toolbar, text="💾 保存内容修改", command=app.event_handlers._save_edited_section_content, bootstyle="success", state="disabled")
    app.save_section_btn.pack(side=RIGHT)
    
    app.editing_status_label = ttk.Label(right_pane, text="请从左侧加载并选择一个章节进行编辑", bootstyle="secondary")
    app.editing_status_label.pack(fill=X, pady=(5,5))

    editor_container = ttk.Frame(right_pane)
    editor_container.pack(fill=BOTH, expand=True)

    editor_scrollbar = ttk.Scrollbar(editor_container, orient=VERTICAL)
    editor_scrollbar.pack(side=RIGHT, fill=Y)
    
    app.section_editor = tk.Text(editor_container, wrap='word', font=("Consolas", 10), state="disabled", yscrollcommand=editor_scrollbar.set, undo=True)
    app.section_editor.pack(side=LEFT, fill=BOTH, expand=True)
    editor_scrollbar.config(command=app.section_editor.yview)
    
    app.editable_doc_structure = []
    app.editable_doc_lines = []
    app.currently_editing_section = None