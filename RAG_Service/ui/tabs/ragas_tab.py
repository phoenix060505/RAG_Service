# ui/tabs/ragas_tab.py
import tkinter as tk
from tkinter import scrolledtext
import ttkbootstrap as ttk
from ttkbootstrap.constants import *
from ui.utils.helpers import Tooltip


def create_ragas_tab(app, notebook):
    """创建 RAG 评估标签页"""
    ragas_frame = ttk.Frame(notebook, padding=10)
    notebook.add(ragas_frame, text="📊 RAG 评估")

    paned_window = ttk.PanedWindow(ragas_frame, orient=HORIZONTAL)
    paned_window.pack(fill=BOTH, expand=True)
    left_pane = ttk.Frame(paned_window, padding=5)
    paned_window.add(left_pane, weight=1)

    case_frame = ttk.Labelframe(left_pane, text="1. 评估测试集 (可多选)", padding=10)
    case_frame.pack(fill=BOTH, expand=True, pady=(0, 10))

    # 创建带滚动条的Treeview
    tree_container = ttk.Frame(case_frame)
    tree_container.pack(fill=BOTH, expand=True, pady=5)
    app.ragas_case_tree = ttk.Treeview(
        tree_container,
        columns=("Question",),
        show="headings",
        selectmode="extended",  # 启用多选
        bootstyle="primary"
    )
    app.ragas_case_tree.heading("Question", text="已加载的测试问题")
    app.ragas_case_tree.column("Question", width=250, anchor='w')
    
    vsb = ttk.Scrollbar(tree_container, orient="vertical", command=app.ragas_case_tree.yview)
    hsb = ttk.Scrollbar(tree_container, orient="horizontal", command=app.ragas_case_tree.xview)
    app.ragas_case_tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
    
    app.ragas_case_tree.grid(row=0, column=0, sticky="nsew")
    vsb.grid(row=0, column=1, sticky="ns")
    hsb.grid(row=1, column=0, sticky="ew")
    tree_container.grid_rowconfigure(0, weight=1)
    tree_container.grid_columnconfigure(0, weight=1)

    # 选择按钮
    selection_frame = ttk.Frame(case_frame)
    selection_frame.pack(fill=X, pady=(5, 0))
    select_all_btn = ttk.Button(selection_frame, text="全选", command=app.event_handlers.select_all_cases, bootstyle="secondary-outline")
    select_all_btn.pack(side=tk.LEFT, expand=True, fill=X, padx=(0, 5))
    deselect_all_btn = ttk.Button(selection_frame, text="全不选", command=app.event_handlers.deselect_all_cases, bootstyle="secondary-outline")
    deselect_all_btn.pack(side=tk.LEFT, expand=True, fill=X)
    
    # 功能按钮
    button_frame = ttk.Frame(case_frame)
    button_frame.pack(fill=X, pady=(10, 0))
    edit_cases_btn = ttk.Button(button_frame, text="➕ 加载/编辑", command=app.event_handlers.open_test_case_editor, bootstyle="primary-outline")
    edit_cases_btn.pack(side=tk.LEFT, expand=True, fill=X, padx=(0, 5))
    Tooltip(edit_cases_btn, "打开一个新窗口，用于手动添加、修改或删除测试用例。")
    app.nav_buttons['edit_cases_btn'] = edit_cases_btn
    generate_btn = ttk.Button(button_frame, text="🤖 自动生成", command=app.event_handlers.generate_test_cases_ui, bootstyle="info-outline")
    generate_btn.pack(side=tk.LEFT, expand=True, fill=X)
    Tooltip(generate_btn, "从一个源文档（如 .md 或 .pdf）自动生成评估用的问答对。")
    app.nav_buttons['generate_cases_btn'] = generate_btn
    
    # 运行区域
    run_frame = ttk.Labelframe(left_pane, text="2. 运行评估", padding=10)
    run_frame.pack(fill=X, pady=10)
    app.ragas_start_btn = ttk.Button(run_frame, text="🚀 开始评估选中项", command=app.event_handlers.start_ragas_evaluation, bootstyle="success")
    app.ragas_start_btn.pack(fill=X, ipady=5)
    Tooltip(app.ragas_start_btn, "使用上方列表中选中的测试用例，对当前RAG系统进行全面的性能评估。")
    app.nav_buttons['start_ragas'] = app.ragas_start_btn

    # --- 右侧：结果展示 ---
    right_pane = ttk.Frame(paned_window, padding=5)
    paned_window.add(right_pane, weight=4)
    result_frame = ttk.Labelframe(right_pane, text="评估结果", padding=10)
    result_frame.pack(fill=BOTH, expand=True)

    results_tree_container = ttk.Frame(result_frame)
    results_tree_container.pack(fill=BOTH, expand=True, pady=(0, 5))
    results_tree_container.grid_rowconfigure(0, weight=1)
    results_tree_container.grid_columnconfigure(0, weight=1)

    all_metrics = ("question", "faithfulness", "answer_relevancy", "context_recall", "context_precision", "context_relevancy", "answer_correctness")
    app.ragas_results_tree = ttk.Treeview(results_tree_container, columns=all_metrics, show="headings", bootstyle="primary")
    
    results_vsb = ttk.Scrollbar(results_tree_container, orient="vertical", command=app.ragas_results_tree.yview)
    results_hsb = ttk.Scrollbar(results_tree_container, orient="horizontal", command=app.ragas_results_tree.xview)
    app.ragas_results_tree.configure(yscrollcommand=results_vsb.set, xscrollcommand=results_hsb.set)

    app.ragas_results_tree.grid(row=0, column=0, sticky="nsew")
    results_vsb.grid(row=0, column=1, sticky="ns")
    results_hsb.grid(row=1, column=0, sticky="ew")

    app.ragas_results_tree.heading("question", text="评估问题", anchor='w')
    app.ragas_results_tree.heading("faithfulness", text="忠实度", anchor='center')
    app.ragas_results_tree.heading("answer_relevancy", text="答案相关性", anchor='center')
    app.ragas_results_tree.heading("context_recall", text="上下文召回", anchor='center')
    app.ragas_results_tree.heading("context_precision", text="上下文精确", anchor='center')
    app.ragas_results_tree.heading("context_relevancy", text="上下文相关", anchor='center')
    app.ragas_results_tree.heading("answer_correctness", text="答案正确性", anchor='center')
    
    app.ragas_results_tree.column("question", width=300, stretch=False, anchor='w')
    app.ragas_results_tree.column("faithfulness", width=80, stretch=False, anchor='center')
    app.ragas_results_tree.column("answer_relevancy", width=80, stretch=False, anchor='center')
    app.ragas_results_tree.column("context_recall", width=80, stretch=False, anchor='center')
    app.ragas_results_tree.column("context_precision", width=80, stretch=False, anchor='center')
    app.ragas_results_tree.column("context_relevancy", width=80, stretch=False, anchor='center')
    app.ragas_results_tree.column("answer_correctness", width=80, stretch=False, anchor='center')
    
    summary_label = ttk.Label(result_frame, text="评估摘要:", bootstyle="info")
    summary_label.pack(fill=X, pady=(5, 2))
    app.ragas_summary_text = scrolledtext.ScrolledText(result_frame, height=8, wrap='word', font=("微软雅黑", 10), relief="flat", state="disabled")
    app.ragas_summary_text.pack(fill=X, pady=(2, 0))