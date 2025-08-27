# ui/components/left_nav.py
import tkinter as tk
import ttkbootstrap as ttk
from ttkbootstrap.constants import *
from ui.utils.helpers import Tooltip, add_nav_button

def create_left_nav(app, nav_frame):
    """创建左侧导航栏"""
    app.nav_buttons = {}
    # LLM 控制面板
    llm_control_frame = ttk.Labelframe(nav_frame, text="LLM 控制", bootstyle="primary", padding=5)
    llm_control_frame.pack(fill=X, padx=5, pady=(5, 10))
    app.llm_init_label = ttk.Label(llm_control_frame, text="正在初始化...", font=("-size 9"), bootstyle="secondary")
    app.llm_init_label.pack(fill=X, pady=(0, 5))
    add_nav_button(app, llm_control_frame, "test_llm", "测试LLM连接", app.event_handlers.test_llm_connection)
    
    rerank_icon = app.icons.get("sync") 
    rerank_btn = ttk.Button(llm_control_frame, image=rerank_icon, command=app.event_handlers.test_reranker_connection, bootstyle="light")
    rerank_btn.pack(pady=(4,0), fill=X)
    Tooltip(rerank_btn, "测试Reranker连接")
    app.nav_buttons['test_reranker'] = rerank_btn
    
    # 处理设置面板
    processing_control_frame = ttk.Labelframe(nav_frame, text="处理设置", bootstyle="info", padding=10)
    processing_control_frame.pack(fill=X, padx=5, pady=(0, 10))
    app.parallel_processing_var = tk.BooleanVar()
    app.parallel_switch = ttk.Checkbutton(
        processing_control_frame, text="并行处理模式", variable=app.parallel_processing_var,
        command=app.event_handlers.toggle_processing_mode, bootstyle="success-round-toggle"
    )
    app.parallel_switch.pack(fill=X)
    Tooltip(app.parallel_switch, "开启后，将使用多线程并行处理文档块以提高速度；关闭则使用串行模式，速度较慢但更稳定。")
    app.nav_buttons['parallel_switch'] = app.parallel_switch

    ttk.Separator(nav_frame).pack(fill=X, padx=10, pady=10)
    
    # 知识库导入面板
    import_frame = ttk.Labelframe(nav_frame, text="知识库导入", bootstyle="success", padding=10)
    import_frame.pack(fill=X, padx=5, pady=5)
    
    btn_container = ttk.Frame(import_frame)
    btn_container.pack(fill=X)
    btn_container.columnconfigure((0,1), weight=1)

    add_nav_button(app, btn_container, "import_file", "导入文件", app.event_handlers.import_documents, (0,0))
    add_nav_button(app, btn_container, "import_folder", "导入文件夹", app.event_handlers.import_folders, (0,1))
    add_nav_button(app, import_frame, "plus", "追加文件", app.event_handlers.append_documents)

    queue_status_frame = ttk.Frame(import_frame, padding=(0, 10))
    queue_status_frame.pack(fill=X)
    
    app.queue_status_label = ttk.Label(queue_status_frame, text="队列中: 0 个文件", font=("-size 9"))
    app.queue_status_label.pack(side=LEFT, fill=X, expand=True)

    manage_queue_btn = ttk.Button(queue_status_frame, text="管理", command=app.event_handlers.manage_file_queue_ui, bootstyle="primary-link", width=4)
    manage_queue_btn.pack(side=RIGHT, padx=(0, 5))
    Tooltip(manage_queue_btn, "查看并管理待处理文件队列")
    app.nav_buttons['manage_queue'] = manage_queue_btn

    clear_queue_btn = ttk.Button(queue_status_frame, text="清空", command=app.event_handlers.clear_file_queue, bootstyle="danger-link", width=4)
    clear_queue_btn.pack(side=RIGHT)
    Tooltip(clear_queue_btn, "清空待处理文件队列")
    app.nav_buttons['clear_queue'] = clear_queue_btn
    
    start_proc_btn = ttk.Button(import_frame, text="▶️ 开始处理队列", command=app.event_handlers.start_processing_queue, bootstyle="success")
    start_proc_btn.pack(fill=X, pady=(5,0))
    app.nav_buttons['start_processing'] = start_proc_btn

    ttk.Separator(nav_frame).pack(fill=X, padx=10, pady=10)
    
    # 其他功能按钮
    add_nav_button(app, nav_frame, "outline", "查看大纲", app.event_handlers.show_handbook_outline_ui)
    add_nav_button(app, nav_frame, "processed_docs", "查看已处理文档", app.event_handlers.show_processed_documents_ui)
    add_nav_button(app, nav_frame, "sync", "同步向量库", app.event_handlers.sync_vector_db)
    add_nav_button(app, nav_frame, "history", "版本历史", app.event_handlers.show_version_history_ui)
    
    ttk.Separator(nav_frame).pack(fill=X, padx=10, pady=10)

    add_nav_button(app, nav_frame, "clear_db", "清空向量数据库", app.event_handlers.clear_chromadb_ui)
    add_nav_button(app, nav_frame, "clear_cache", "清除所有缓存", app.event_handlers.clear_cache_ui)
    
    # 底部系统级按钮
    restore_btn = ttk.Button(nav_frame, image=app.icons.get("restore"), command=app.event_handlers.restore_template_handbook_ui, bootstyle="danger-outline")
    restore_btn.pack(side=BOTTOM, pady=(0, 20), padx=10, fill=X)
    Tooltip(restore_btn, "恢复模板手册 (危险操作!)")
    app.nav_buttons['restore'] = restore_btn
    
    restart_btn = ttk.Button(nav_frame, text="🔄 重启程序", command=app.event_handlers._restart_application, bootstyle="warning-outline")
    restart_btn.pack(side=BOTTOM, pady=5, padx=10, fill=X)
    Tooltip(restart_btn, "重新启动应用程序以应用代码更改")
    app.nav_buttons['restart'] = restart_btn
    
    ttk.Separator(nav_frame).pack(side=BOTTOM, fill=X, padx=10, pady=5)